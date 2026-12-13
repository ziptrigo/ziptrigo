"""The account-wide data export (issue #416, "Download your data"): see
`apps.core.account_export` for what an app registers and the modules here for the rest:

- `options` -- what the dialog chose (formats, files, which apps), parsed and validated;
- `planning` -- reading and planning the stored files, the quote, the refusals and creating the
  export (the charge across apps in one transaction);
- `content` -- what part 1 holds besides stored files: every app's JSON and XLSX, the schemas,
  `manifest.json` and `README.txt`;
- `lifecycle` -- the `ExportKind` for the shared engine (`apps.core.services.exports`) and the
  functions that call it (build, resume, finish, fail, download, expire, delete);
- `code` -- the emailed code that starts an export;
- `limits` -- the abuse limits (one at a time, three in 30 days);
- `storage` -- where the zips are kept (the registry hook file transfer fills);
- `emails`, `naming`, `errors` -- the ready email, the zip names and what is refused.
"""
