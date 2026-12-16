# Training on PT

## Check prerequisites

1. Require Linux on a cluster development machine and Python 3.10 or newer.
   Run `clusterx-preflight --cwd <project> --tmpdir <configured-tmpdir>`.
2. If `clusterx` is missing, report that it is a required runtime dependency.
   Direct the user to the current company-internal Clusterx distribution
   channel and recommend an isolated Python/Conda environment. Do not attempt
   to fetch, install, or update Clusterx from this Skill.
3. If configuration is missing, guide the user through `clusterx` interactive
   configuration or copy `../assets/clusterx.example.yaml` to a protected config
   and fill it locally. Never ask the user to paste secrets into chat.
4. Run `clusterx-exec --cwd <project> -- --version`, then use the same wrapper for `--help` and the requested
   subcommand's `--help`. Prefer the installed CLI over the reference snapshot
   and report material differences. This Skill requires the tested Clusterx
   version 2026.10.19. Resolve a preflight version mismatch before job operations;
   do not emulate the new mount options on older versions.
5. Require a shared `tmpdir` mounted at the same path on the development
   machine and job.

## Submit a job

1. Collect the command, job name, queue, image, node count, GPUs, any explicit CPU or memory requests,
   mounts, and any retry, include/exclude, RDMA, cluster, machine type,
   `sp-block`, or privileged settings.
2. For SSP, require a non-empty job name of at most 32 Unicode characters.
   Shorten it before previewing; the service rejects longer names before job
   creation.
3. Check [resource policy](resource-policy.md). For GPU runs, keep explicitly requested resources and let Client 5.1 fill missing CPU or memory. Verify the preview per node and in total. Resolve training limits for the
   same project and queue. Use Monitor for estimates only when the target matches.
4. Validate mounts. Accept `TYPE:ID:PATH[:SUBDIR][:ACCESS_MODE]` or a JSON
   object with an optional `access_mode`. Keep JSON quoted as one shell argument;
   append a trailing comma inside that argument to avoid the tested CLI's JSON
   coercion bug (see the CLI reference).
   Use `::ro` when no subdirectory is needed. A per-mount mode overrides the
   global `--mount-access-mode` / `--access-mode`, which overrides the config
   `ssp.mount_access_mode`; unspecified AFS and PV_OCEANSTOR mounts default to
   read-write. Preserve configured permissions unless the user requests a
   change. Read the mount examples in the CLI reference for aliases and pitfalls.
   The service rejects mixed read-only/read-write mounts of the same file volume
   even at different paths; use distinct volumes when different modes are needed.
   When a smoke manifest declares `target_source: clusterx_config`, resolve
   the selected protected config, derive generic runtime targets from every
   `PV_AFS` and `PV_AOSS` `mount_path`, and never ask the user to supply those
   paths. Do not display the generated target arguments. Require at least one
   configured mount of each type requested by the manifest. Resolve each target's
   effective access mode and pass repeated `--target-access ALIAS=ro|rw` to the
   storage smoke. A read-only target needs the deterministic `payload.bin` fixture
   prepared from the development machine at
   `<mount>/.clusterx-smoke/<run-id>/<alias>/payload.bin`; its checks read that
   fixture and require a fresh write to be denied. Clean its fixture from the
   development machine after the job. Never change a read-only mount to writable
   just to run the test. An unspecified non-file volume is not proof of either
   permission: report the tested expectation and inspect runtime evidence.
5. Invoke a runner by absolute path, such as
   `bash /absolute/path/to/runner.sh`, and pass runtime settings through
   repeated `-e KEY=VALUE` options. Never use `bash -c`, `bash -lc`, or the
   corresponding command-string mode of another shell: Clusterx 2026.10.19
   joins command arguments without preserving shell quoting, and the wrapper
   rejects these unsafe forms before submission.
6. Build the command without submitting it. Use
   `clusterx-exec --cwd <project> --preview -- run <arguments>` to check the
   resource request and show possible queue and group impacts. For an authorized
   submission, repeat the same wrapper command without `--preview`.
7. Pipe previews built outside the wrapper through `clusterx-redact`.
8. Show the redacted command plus a concise resource and risk summary.
9. If the user explicitly requested submission and the command matches that
   request, execute it without another confirmation. If the user requested
   only a preview, stop after the preview.
10. Do not add `--enable-privileged` unless the user explicitly requested it.
   Ask before adding it later because that expands the authorized risk.
11. Capture the job ID and report the initial status without exposing
   credentials.
12. Suggest the relevant `get-job`, `log`, or `stats` follow-up.

For explicit placement, use only platform-confirmed hostnames on the target queue.
