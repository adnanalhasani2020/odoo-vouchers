# Local runtime validation — Odoo 20

The GitHub static check is not an installation, ORM, PostgreSQL, QWeb, mail or accounting test. Run on a trusted local development machine with Python 3.12–3.14, Odoo requirements and PostgreSQL 16+. Do not use a production database. The runner refuses nonempty databases, arbitrary CLI options and remote database hosts. It does not create/drop the database or modify original checkouts.

Compatible checkout sources inspected during development:
- adnanalhasani2020/odoo, branch 20.0
- adnanalhasani2020/odoo-phone-identity, branch 20.0
- adnanalhasani2020/odoo-merchant-accounts, branch integration/merchant-runtime-candidate
- adnanalhasani2020/odoo-family, branch main (full mode)
- this repository, feature/voucher-workflow until reviewed/merged

Use reviewed checkout commits and keep their SHA values with test results. Obtain private repos via your own authorized GitHub access; never place access tokens in files, logs or the chat. No private dependency code is copied to this public repository.

Example environment (replace paths with existing checkouts):
    export ODOO_DIR=/opt/dev/odoo
    export PHONE_DIR=/opt/dev/odoo-phone-identity
    export MERCHANT_DIR=/opt/dev/odoo-merchant-accounts
    export FAMILY_DIR=/opt/dev/odoo-family
    export PYTHON=/opt/dev/venv/bin/python
    export PGUSER=odoo
    export PGHOST=127.0.0.1
    export ODOO_DB=voucher_test_full_01

First run source compatibility:
    bash checks/run_odoo_tests.sh full --preflight-only

Create a fresh local empty database using an authorized PostgreSQL role, then run:
    bash checks/run_odoo_tests.sh full

Use core instead of full for base vouchers without family/business. PostgreSQL password can be provided through standard PGPASSWORD or local PostgreSQL authentication. The runner writes a temporary private config (0600) and isolated data directory, removes them after execution, and disables HTTP and cron. It never prints the password. A new empty database is required for each test run. Review Odoo's full output; source preflight is not proof that tests passed.

Additional gates before production: upgrade existing disposable DB clone with migration; verify native reports with PDF renderer; authenticated mobile QWeb forms, native mail delivery, concurrency and lost response retry; review accountant permissions and company settings before enabling the pilot. No production rollout or remote financial actions have been performed.

Full mode now includes both optional POS adapters and checks native POS/family checkout source contracts. Core mode does not install POS. POS fixture installation and end-to-end testing remain pending.

## Reproducible results and private dependencies

The source preflight now also checks the native reversal method, the historical
currency rate interface, the single-partial reconciliation preview and the
native residual/exchange fields. It prints the checkout commit IDs and whether
each checkout is dirty, but never remote URLs or credentials. Keep this evidence
with the Odoo test summary. A dirty or unverified checkout is not a reproducible
release candidate.

Phone identity and merchant accounts currently require private repository
access. Do not put their tokens or source in this public repository or run
private-source tests in public Actions logs. Use existing authorized local
checkouts and the disposable local database runner above. An optional private
CI runner would require separately configured read-only access and an approved
runner budget; no such workflow is enabled here.

Record the source-preflight result, ORM installation/test result, and subsequent
authenticated HTTP/mobile and device tests separately. Do not enable voucher
posting in production based on static or Flutter tests alone.
