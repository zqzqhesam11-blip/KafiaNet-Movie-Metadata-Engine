# Ka0SGFX source pin

KafiaNet's Red Dead desktop patcher builds its Android bootstrap and native bridge
from the upstream Ka0SGFX source repository, pinned as a Git submodule:

- Repository: https://github.com/ulolol/Ka0SGFX
- Commit: ab87e9567254bd1f35d28bada8ba30b50e655bd4
- License: GNU Affero General Public License v3.0 (AGPL-3.0)
- Upstream license file: third_party/Ka0SGFX/LICENSE

The Windows build checks out this exact source revision. The small
tools/prepare_kaosgfx_build.py adjustment only replaces upstream hard-coded
macOS Android SDK paths with paths from the configured Android SDK.

The patcher is built as a separate command-line Java application and invoked
by the Red Dead-only Python workflow. The source and build instructions for
this adapted tool are kept in this repository. Do not remove or replace the
upstream license and notices when updating the pin.
