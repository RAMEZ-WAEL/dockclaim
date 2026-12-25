# Installation and troubleshooting

## Try it: the demo in Docker

You need Linux, Docker with the Compose plugin, and about 10 GB of free disk space. No Odoo, Python or Node on the host.

```sh
make doctor
make demo
make credentials
```

The first build downloads Odoo, Chromium and the check tools. Later starts take well under a minute. The address and port
are printed at the end. Everything listens on 127.0.0.1.

| Command | Effect on your data |
| --- | --- |
| `make demo` again | Kept. Missing demo records are added, the module is updated |
| `make stop` | Kept |
| `make clean` | Deleted, after you type the project name |

## Install the addon in your own Odoo 19

DockClaim needs Odoo 19.0 and only depends on `purchase_stock`. **Try it on a copy of your database first.** It has not
been used in production.

1. Copy `addons/dock_claim` into a folder of your `addons_path`.
2. Restart Odoo, activate the developer mode, choose **Apps**, **Update Apps List** and install **DockClaim**.
   Or: `odoo -d <database> -i dock_claim --stop-after-init`.
3. Give people one of the roles **Dock Clerk**, **Claims Approver** or **Settlement Accountant**. The administrator gets
   none automatically.
4. **Settings**, **Purchase**: default supplier deadline, reminder days, payment hold and the approver who gets the
   activities. A supplier can have its own deadline on the contact form.
5. For large databases set `jit = off` in PostgreSQL. [benchmarks.md](benchmarks.md) shows why.

## Update from 19.0.1.0.0

Replace the folder and run `odoo -d <database> -u dock_claim --stop-after-init`. No manual step is needed. Existing claims
ask for a credit note, as before, and the new amounts are calculated during the update. `make upgrade` tests this with the
old release and its data.

## Uninstall

Claims, reservations and accepted losses are deleted. Transfers, bills, credit notes and payments stay, because they are
ordinary Odoo documents. The payment hold ends.

## Troubleshooting

| Problem | Reason and solution |
| --- | --- |
| `port ... is in use` | Change `HTTP_PORT` in `.env` and run `make demo` again |
| `the Docker daemon is not reachable` | Start Docker, or add your user to the `docker` group |
| The first build takes more than ten minutes | Without the `buildx` plugin, Docker uses its old builder, which cannot reuse as much. It works, only slower. `SKIP_BUILD=1 make test` uses the image that is already there |
| Odoo does not become healthy | `make logs` shows the server log |
| The PDF has no layout | wkhtmltopdf loads the styles from `web.base.url`. The server has to reach that address itself. If not, set the system parameter `report.url` |
| The shortage list is slow | Check `SHOW jit;` in PostgreSQL, it should be `off` |
| A browser test stops before its first step with a DevTools timeout | The machine was too busy to answer within Odoo's fixed ten seconds, mostly because of its disk. Run it again, or with fewer parallel groups: `WORKERS=2 make test` |
| You want a fresh demo | `make clean`, then `make demo` |

## Messages of DockClaim

| Message | What to do |
| --- | --- |
| *... units are claimed as missing, but only ... are* | The rest arrived, is still expected, or is in another claim. The message lists the quantities |
| *... only ... of the ... claimed units are on a posted vendor bill* | Wait for the bill. Goods that were never billed need a plain return |
| *Select the lots or serial numbers that go back* | The product is tracked. Pick the damaged units in the claim line |
| *... cannot be claimed. ... or it is a kit* | Kits are not supported, see the [product brief](product-brief.md#not-in-scope) |
| *... of this bill is under an open supplier claim. Pay at most ...* | Pay the offered amount, or settle the claim |
| *Only ... can submit this claim* | A claim is submitted by the person who raised it |
