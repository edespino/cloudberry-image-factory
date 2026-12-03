# partner-workstation/rocky9

Rocky 9 workstation for engineers who reach a SynxDB Cloud deployment through Omnistrate. Not a compile host. Not a database image.

Login user is `rocky`. A login shell includes `/usr/local/bin` on `PATH`, so `kubectl` is found without a full path. The root volume uses `alias/partner-workstation-ami`, so the registered image can be shared. No credentials, no AWS profile, no kubeconfig, no account id, and no cell id are baked in.

Claude Code is installed for `rocky` at `/home/rocky/.local/bin/claude`. Go is not on this image. Java is not on this image. Swap is not configured.

The cell path is `omnistrate-ctl login`, then `deployment-cell update-kubeconfig`. Default kube role stays `cluster-reader`.
