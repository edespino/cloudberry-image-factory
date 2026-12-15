#!/usr/bin/env python3
"""Check stored sha256 and sha512 pins before an image build.

Reads only the shell provisioners named by this target's main.pkr.hcl, and
only the CPU architecture that image builds. A literal NAME_SHA256 or
NAME_SHA512 assignment is a pin. A checksum the provisioner downloads at
install time is not, and is left to that provisioner.

Usage: check-pinned-checksums.py path/to/main.pkr.hcl
"""

from __future__ import annotations

import hashlib
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


MAX_BYTES = 200 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 30

PROVISIONER_HEADER = re.compile(r'\bprovisioner\s+"[^"]+"\s*\{')
PROVISIONER_SCRIPT = re.compile(r'(?m)^\s*script\s*=\s*"([^"]*)"')
ARCH_ASSIGN = re.compile(
    r'(?m)^[ \t]*architecture[ \t]*=[ \t]*"(x86_64|arm64)"'
)
UNAME_CASE = re.compile(
    r'^[ \t]*case[ \t]+(?:"\$\(uname -m\)"|"\\\$\(uname -m\)")[ \t]+in[ \t]*$'
)
ANY_CASE = re.compile(r"^[ \t]*case[ \t]")
ARM_HEADER = re.compile(r"^[ \t]*(\*|[A-Za-z0-9_|-]+)\)(.*)$")
PIN_NAME = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)_(SHA256|SHA512)\Z")
VAR_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
QUOTED = re.compile(r"""["']([^"'\n]*)["']""")


class PinError(Exception):
    """The template or a provisioner does not yield one https URL per pin."""


class FetchError(Exception):
    """The pin URL could not be downloaded. The response body is not kept."""


@dataclass(frozen=True)
class Pin:
    script: str
    label: str
    algo: str
    expected: str
    url: str


def strip_full_line_comments(content: str, markers: tuple[str, ...]) -> str:
    """Drop full-line comments. Inline comments are left in place."""
    kept: list[str] = []
    for line in content.splitlines():
        if line.lstrip().startswith(markers):
            kept.append("")
        else:
            kept.append(line)
    return "\n".join(kept)


def provisioner_blocks(content: str) -> list[str]:
    """Top-level provisioner blocks, in order, with comments removed."""
    content = strip_full_line_comments(content, ("#", "//"))
    blocks: list[str] = []
    for match in PROVISIONER_HEADER.finditer(content):
        depth = 0
        for index in range(match.end() - 1, len(content)):
            if content[index] == "{":
                depth += 1
            elif content[index] == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(content[match.start() : index + 1])
                    break
        else:
            raise PinError("unterminated provisioner block")
    return blocks


def image_arch(hcl_text: str, hcl_path: Path) -> str:
    """CPU architecture this image builds: x86_64 or arm64."""
    stripped = strip_full_line_comments(hcl_text, ("#", "//"))
    found = set(ARCH_ASSIGN.findall(stripped))
    if len(found) > 1:
        raise PinError("template sets both x86_64 and arm64")
    if len(found) == 1:
        return next(iter(found))
    if "arm64" in hcl_path.parent.name:
        return "arm64"
    quoted = re.findall(r'"([^"]*)"', stripped)
    has_arm = any("arm64" in value for value in quoted)
    has_amd = any("amd64" in value for value in quoted)
    if has_arm and has_amd:
        raise PinError("template names both arm64 and amd64")
    if has_arm:
        return "arm64"
    return "x86_64"


def _classify_arm(pattern: str, arch: str) -> str:
    if pattern == "*":
        return "default"
    alternatives = pattern.split("|")
    if arch == "x86_64" and "x86_64" in alternatives:
        return "specific"
    if arch == "arm64" and any(item in ("aarch64", "arm64") for item in alternatives):
        return "specific"
    return "no"


def _split_arms(interior: list[str]) -> list[tuple[str, list[str]]]:
    arms: list[tuple[str, list[str]]] = []
    pattern: str | None = None
    body: list[str] = []
    depth = 0
    for line in interior:
        stripped = line.strip()
        if pattern is None and depth == 0:
            if stripped == "":
                continue
            match = ARM_HEADER.match(line)
            if match is None:
                raise PinError("expected an architecture arm")
            pattern = match.group(1).strip()
            rest = match.group(2).strip()
            if rest.endswith(";;"):
                rest = rest[:-2].strip()
                if rest:
                    body.append(rest)
                arms.append((pattern, body))
                pattern = None
                body = []
            elif rest:
                body.append(rest)
            continue
        if ANY_CASE.match(line):
            depth += 1
            body.append(line)
            continue
        if depth > 0 and stripped == "esac":
            depth -= 1
            body.append(line)
            continue
        if depth == 0 and (stripped == ";;" or stripped.endswith(";;")):
            if stripped != ";;":
                body.append(line[: line.rfind(";;")].rstrip())
            arms.append((pattern, body))
            pattern = None
            body = []
            continue
        body.append(line)
    if pattern is not None or depth != 0:
        raise PinError("unterminated architecture arm")
    return arms


def _select_arm(arms: list[tuple[str, list[str]]], arch: str) -> list[str]:
    specific = [body for pattern, body in arms if _classify_arm(pattern, arch) == "specific"]
    default = [body for pattern, body in arms if _classify_arm(pattern, arch) == "default"]
    if len(specific) > 1:
        raise PinError("multiple architecture arms match")
    if len(specific) == 1:
        return specific[0]
    if len(default) == 1:
        return default[0]
    raise PinError("no architecture arm matches this image")


def _find_esac(lines: list[str], start: int) -> int:
    depth = 1
    for index in range(start + 1, len(lines)):
        if ANY_CASE.match(lines[index]):
            depth += 1
        elif lines[index].strip() == "esac":
            depth -= 1
            if depth == 0:
                return index
    raise PinError("unterminated architecture case")


def splice_uname_cases(text: str, arch: str) -> str:
    """Keep the uname -m arm for this image and drop the other arms."""
    lines = text.splitlines()
    output: list[str] = []
    index = 0
    while index < len(lines):
        if UNAME_CASE.match(lines[index]):
            end = _find_esac(lines, index)
            selected = _select_arm(_split_arms(lines[index + 1 : end]), arch)
            output.extend(splice_uname_cases("\n".join(selected), arch).splitlines())
            index = end + 1
            continue
        output.append(lines[index])
        index += 1
    return "\n".join(output)


def _resolve(value: str, env: dict[str, str], stack: frozenset[str] = frozenset()) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        if name not in env:
            return match.group(0)
        if name in stack:
            raise PinError(f"assignment cycle in {name}")
        return _resolve(env[name], env, stack | {name})

    return VAR_REF.sub(replace, value)


def _read_single(line: str, index: int) -> tuple[str, int] | None:
    end = line.find("'", index + 1)
    if line[index:index + 1] != "'" or end < 0:
        return None
    return line[index + 1 : end], end + 1


def _read_double(line: str, index: int) -> tuple[str, int, bool] | None:
    """Quoted text, the next index, and whether an unescaped $ remains."""
    if line[index:index + 1] != '"':
        return None
    chars: list[str] = []
    expansive = False
    index += 1
    while index < len(line):
        char = line[index]
        if char == "\\" and index + 1 < len(line):
            chars.append(line[index + 1])
            index += 2
            continue
        if char == '"':
            return "".join(chars), index + 1, expansive
        if char == "$":
            expansive = True
        chars.append(char)
        index += 1
    return None


def _read_bare(line: str, index: int) -> tuple[str, int, bool] | None:
    start = index
    while index < len(line) and line[index] not in " \t'\"":
        index += 1
    if index == start:
        return None
    raw = line[start:index]
    chars: list[str] = []
    expansive = False
    cursor = 0
    while cursor < len(raw):
        if raw[cursor] == "\\" and cursor + 1 < len(raw):
            chars.append(raw[cursor + 1])
            cursor += 2
            continue
        if raw[cursor] == "$":
            expansive = True
        chars.append(raw[cursor])
        cursor += 1
    return "".join(chars), index, expansive


def _parse_assignment(line: str) -> tuple[str, str, bool] | None:
    """One assignment as bash stores it.

    The third value is true when the stored text is literal. A hash is a
    comment only after whitespace. Single quotes do not expand. None means
    the line is not one simple assignment.
    """
    match = re.match(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*)=", line)
    if match is None:
        return None
    name = match.group(1)
    index = match.end()
    if index < len(line) and line[index] in " \t":
        while index < len(line) and line[index] in " \t":
            index += 1
        if index >= len(line) or line[index] == "#":
            return name, "", True
        return None
    value = ""
    expansive = False
    while index < len(line) and line[index] not in " \t":
        if line[index] == "'":
            part = _read_single(line, index)
            if part is None:
                return None
            text, index = part
        elif line[index] == '"':
            part = _read_double(line, index)
            if part is None:
                return None
            text, index, part_expansive = part
            expansive = expansive or part_expansive
        else:
            part = _read_bare(line, index)
            if part is None:
                return None
            text, index, part_expansive = part
            expansive = expansive or part_expansive
        value += text
    while index < len(line) and line[index] in " \t":
        index += 1
    if index < len(line) and line[index] != "#":
        return None
    return name, value, not expansive


def _is_https(url: str) -> bool:
    if any(marker in url for marker in ("$", " ", "\n", "\r")):
        return False
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    if parts.username or parts.password or "@" in parts.netloc:
        return False
    return True


def _mentions(raw: str, prefix: str) -> bool:
    return re.search(
        r"\$\{?" + re.escape(prefix) + r"(?:_|[^A-Za-z0-9_]|$)",
        raw,
    ) is not None


def _url_for(prefix: str, label: str, env: dict[str, str], active: str) -> str:
    preferred = prefix + "_URL"
    if preferred in env:
        resolved = _resolve(env[preferred], env)
        if not _is_https(resolved):
            raise PinError(f"no URL for {label}")
        return resolved
    found: list[str] = []
    for raw in QUOTED.findall(active):
        if not _mentions(raw, prefix):
            continue
        resolved = _resolve(raw, env)
        if _is_https(resolved) and resolved not in found:
            found.append(resolved)
    if len(found) != 1:
        why = "no URL" if not found else "ambiguous URL"
        raise PinError(f"{why} for {label}")
    return found[0]


def _pins_in_script(script_path: Path, relative: str, arch: str) -> list[Pin]:
    active = splice_uname_cases(
        strip_full_line_comments(script_path.read_text(encoding="utf-8"), ("#",)),
        arch,
    )
    env: dict[str, str] = {}
    literals: list[tuple[str, str]] = []
    for line in active.splitlines():
        parsed = _parse_assignment(line)
        if parsed is None:
            continue
        name, value, literal = parsed
        env[name] = value
        if literal:
            literals.append((name, value))

    pins: list[Pin] = []
    seen: dict[str, str] = {}
    for name, value in literals:
        parsed = PIN_NAME.fullmatch(name)
        if parsed is None:
            continue
        algo = parsed.group(2).lower()
        width = 64 if algo == "sha256" else 128
        if re.fullmatch(rf"[0-9a-f]{{{width}}}", value) is None:
            raise PinError(f"{name} is not {width} lowercase hex characters")
        if name in seen:
            if seen[name] != value:
                raise PinError(f"conflicting pins for {name}")
            continue
        seen[name] = value
        prefix = parsed.group(1)
        pins.append(
            Pin(
                script=relative,
                label=name,
                algo=algo,
                expected=value,
                url=_url_for(prefix, name, env, active),
            )
        )
    return pins


def _repo_root(hcl_path: Path) -> Path:
    for parent in hcl_path.parents:
        if parent.name == "vm-images":
            return parent.parent
    raise PinError("main.pkr.hcl is not under vm-images")


def _provisioner_scripts(hcl_path: Path, hcl_text: str, repo: Path) -> list[Path]:
    found: list[Path] = []
    for block in provisioner_blocks(hcl_text):
        for raw in PROVISIONER_SCRIPT.findall(block):
            if raw == "" or Path(raw).is_absolute() or "\\" in raw:
                raise PinError("provisioner script path must stay inside the repo")
            resolved = (hcl_path.parent / raw).resolve()
            if not resolved.is_relative_to(repo):
                raise PinError("provisioner script path must stay inside the repo")
            if not resolved.is_file():
                raise PinError(f"provisioner script is missing: {raw}")
            if resolved not in found:
                found.append(resolved)
    return found


def collect_pins(hcl_path: Path) -> list[Pin]:
    """Stored pins for the provisioners this image runs. Does not download."""
    hcl_path = hcl_path.resolve()
    if not hcl_path.is_file():
        raise PinError(f"Packer file is missing: {hcl_path}")
    text = hcl_path.read_text(encoding="utf-8")
    repo = _repo_root(hcl_path)
    arch = image_arch(text, hcl_path)
    pins: list[Pin] = []
    for script in _provisioner_scripts(hcl_path, text, repo):
        relative = script.relative_to(repo).as_posix()
        pins.extend(_pins_in_script(script, relative, arch))
    return pins


class _HttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_https(newurl):
            raise urllib.error.URLError("redirect is not https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_url(url: str, algo: str) -> str:
    """Stream the URL and return the hex digest. The body is not stored."""
    if not _is_https(url):
        raise FetchError("refusing url that is not https")
    if algo not in ("sha256", "sha512"):
        raise FetchError("unknown digest algorithm")
    opener = urllib.request.build_opener(_HttpsRedirect)
    request = urllib.request.Request(url, method="GET")
    try:
        response = opener.open(request, timeout=FETCH_TIMEOUT_SECONDS)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FetchError("fetch failed") from exc
    with response:
        if not _is_https(response.geturl()):
            raise FetchError("final url is not https")
        length = response.headers.get("Content-Length")
        if length is not None and length.isdigit() and int(length) > MAX_BYTES:
            raise FetchError("download exceeds 200MB")
        hasher = hashlib.new(algo)
        total = 0
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                raise FetchError("download exceeds 200MB")
            hasher.update(chunk)
    return hasher.hexdigest()


def check(hcl_path: Path, fetch=fetch_url) -> int:
    """Return 0 when every stored pin matches. Print one line when there are none."""
    try:
        pins = collect_pins(hcl_path)
    except PinError as exc:
        print(f"pinned checksum error: {exc}", file=sys.stderr)
        return 1
    if not pins:
        print("pinned checksums: none")
        return 0
    failed = False
    for pin in pins:
        try:
            computed = fetch(pin.url, pin.algo)
        except FetchError:
            print(
                f"pinned checksum fetch failed: {pin.label}\n"
                f"script: {pin.script}\n"
                f"url: {pin.url}",
                file=sys.stderr,
            )
            failed = True
            continue
        if computed != pin.expected:
            print(
                f"pinned checksum mismatch: {pin.label}\n"
                f"script: {pin.script}\n"
                f"url: {pin.url}\n"
                f"expected: {pin.expected}\n"
                f"computed: {computed}"
            )
            failed = True
            continue
        print(f"pinned checksum ok: {pin.script} {pin.label}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print(
            "usage: check-pinned-checksums.py path/to/main.pkr.hcl",
            file=sys.stderr,
        )
        return 2
    return check(Path(args[0]))


if __name__ == "__main__":
    sys.exit(main())
