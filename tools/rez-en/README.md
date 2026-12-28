# UnrealReZen Windows build

This folder adds an isolated Windows build path for UnrealReZen. It does not change the movie-metadata application, its production workflows, the Windows installer workflow, or any game assets.

## Source pinning

The source is included as a Git submodule so its upstream ownership and license remain explicit:

- UnrealReZen: `rm-NoobInCoding/UnrealReZen`, commit `bf9e8de4abb63b80267f3895bbb83e8b86f53df5` (GPL-3.0).
- Nested CUE4Parse: `FabianFG/CUE4Parse`, commit `9539d4d86aef568f27957796249891d125d2c223` (Apache-2.0 in the pinned project metadata).

Do not update either pin without reviewing the source diff and updating the expected commit values in `Build-UnrealReZen.ps1`.

## Build through GitHub Actions

Open **Actions → Build UnrealReZen (Windows) → Run workflow** on branch `feature/rez-encrypt-output-build-20261228`. A push affecting only these tool files also triggers this separate workflow.

The workflow:

1. Checks out the KafiaNet repository without recursively cloning every optional native test dependency.
2. Fetches the pinned UnrealReZen and CUE4Parse source submodules.
3. Leaves CUE4Parse's nested ACL/benchmark/test submodules out; its project marks native acceleration as optional and continues without it if that optional native build cannot be configured.
4. Installs the .NET 8 SDK on a GitHub-hosted Windows runner.
5. Publishes a self-contained Windows x64 build and verifies the relevant CLI options.
6. Uploads `UnrealReZen-win-x64.zip` as a 14-day Actions artifact.

The artifact is a tool build, not a game patch. It contains the GPL-3.0 license and source commit identifiers. It does not contain any APK, game archives, AES keys, user media, or proprietary Oodle DLL.

## Local build

After cloning this repository, initialize the two required source repositories (not all optional nested native test modules):

~~~powershell
git submodule update --init --depth 1 tools/vendor/UnrealReZen
git -C tools/vendor/UnrealReZen submodule update --init --depth 1 external/CUE4Parse
.\tools\rez-en\Build-UnrealReZen.ps1
~~~

To include a locally obtained Oodle runtime DLL in a local build package, supply its path explicitly:

~~~powershell
.\tools\rez-en\Build-UnrealReZen.ps1 -OodleDllPath "C:\path\to\oo2core_9_win64.dll"
~~~

The GitHub Actions build intentionally does not upload this game-specific DLL. On the current PC01 environment, the existing copy is at:

`C:\Users\cafee-net\AppData\Local\Temp\UnrealReZen_V01\oo2core_9_win64.dll`

## Important compatibility notes

- `--encrypt-output` is optional and defaults to off in the pinned source. It controls encryption of the newly written output container; `--aes-key` is used to read encrypted game archives.
- The build and CLI smoke test do not prove that an output archive will load in eFootball. The resulting archive must still be structurally inspected and tested against a safe copy of the game's files.
- Do not put AES keys, APKs, game archives, or generated face textures in this repository.
