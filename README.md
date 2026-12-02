# Alad Payments for Frappe and ERPNext

`alad_payments` adds [Alad](https://alad.et) as a payment gateway to Frappe and ERPNext, so
customers can pay Payment Requests, sales orders and invoices with Telebirr, CBE and other
Ethiopian banks and wallets. Alad confirms each payment with the bank or wallet before ERPNext
records it.

| Frappe / ERPNext | Python | Supported |
|---|---|---|
| v16 | 3.14 | ✅ |
| v15 | 3.11+ | ✅ |

One branch (`main`) supports both versions. The app requires the
[Payments](https://github.com/frappe/payments) app; ERPNext is optional.

## Install

```bash
cd ~/frappe-bench
bench get-app payments --branch version-16     # or version-15, if not installed yet
bench get-app https://github.com/aladpay/alad-frappe
bench --site your-site install-app alad_payments
```

On Frappe Cloud, add `https://github.com/aladpay/alad-frappe` as a custom app.

## Configure

1. Open **Alad Settings**, paste your API key from the [Alad dashboard](https://dashboard.alad.et)
   and save. Saving checks the key with Alad and creates the **Alad** Payment Gateway.
2. In ERPNext, saving the settings also creates a **Payment Gateway Account** for Alad. Open it,
   pick the ETB bank account payments should be booked to, and set it as default if you like.
3. Create a Payment Request (for example from a Sales Order or Sales Invoice) using the Alad
   gateway account. The customer receives a payment link by email.

Only ETB is supported. Payment Requests in other currencies are rejected.

## How it works

1. When a Payment Request is submitted, the app records the payment in an **Integration
   Request** and puts a link to `/api/method/alad_payments.api.pay?token=…` in the email.
2. When the customer opens the link, the app creates an Alad checkout session, or reuses one
   that is still open, and redirects them to it. Old links keep working: an expired checkout is
   replaced by a new one.
3. Alad sends the customer back to `alad_payments.api.callback` and notifies
   `alad_payments.api.webhook`. Both fetch the checkout session from the Alad API. The webhook
   payload is never trusted, because Alad webhooks are unsigned.
4. When Alad reports the checkout as paid, and the amount and currency match, the Integration
   Request is marked **Completed** and the Payment Request is marked paid. ERPNext then creates
   the Payment Entry. This happens once, however many notifications arrive.

| Alad checkout status | Integration Request | Customer sees |
|---|---|---|
| `paid` / `completed` (amount and currency must match) | Completed | `/payment-success` |
| `pending` | Queued | "Confirming your payment" |
| `cancelled` / `expired` | Cancelled | `/payment-cancel` |
| `failed`, or wrong amount | Failed | `/payment-failed` |

The webhook answers `503` when the Alad API can't be reached, so Alad retries later. Failed API
calls are logged in **Error Log**.

## Development

```bash
bench --site test_site set-config allow_tests true
bench --site test_site run-tests --app alad_payments
```

CI runs the tests on Frappe/ERPNext v15 and v16 with MariaDB, and checks formatting with
`ruff`.

## License

MIT
