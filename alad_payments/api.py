"""Payment endpoints for Alad.

Flow:
1. `AladSettings.get_payment_url` stores the payment in an Integration Request and returns a
   link to `pay`.
2. `pay` creates the Alad checkout session (or reuses an open one) and redirects the payer to it.
3. Alad sends the payer back to `callback`, and notifies `webhook`.

Alad webhooks are not signed, so neither `callback` nor `webhook` trusts the data it receives:
both fetch the checkout session from the Alad API before marking anything as paid.
"""

import json
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import cint, flt, get_url

from alad_payments.client import CANCELLED_STATUSES, FAILED_STATUSES, PAID_STATUSES, AladError

GATEWAY = "Alad"

COMPLETED = "Completed"
CANCELLED = "Cancelled"
FAILED = "Failed"
QUEUED = "Queued"


@frappe.whitelist(allow_guest=True, methods=["GET"])
def pay(token: str):
	"""Send the payer to the Alad payment page for this Integration Request."""
	request = _get_integration_request(token)
	if not request:
		return _show_message(_("Payment link not found"), _("This payment link is not valid."), "red", 404)

	try:
		status, stored = sync_integration_request(request.name)
		if status == COMPLETED:
			return _redirect(_success_url(request.name))
		if status == QUEUED and stored.get("pay_url"):
			return _redirect(stored["pay_url"])
		pay_url = _create_checkout(request.name)
	except AladError as e:
		frappe.log_error(title="Alad checkout failed", message=str(e))
		return _show_message(
			_("Payment unavailable"),
			_("We could not reach the payment provider. Please try again in a few minutes."),
			"red",
			503,
		)
	return _redirect(pay_url)


@frappe.whitelist(allow_guest=True, methods=["GET"])
def callback(token: str, **kwargs):
	"""The payer comes back here from the Alad payment page."""
	request = _get_integration_request(token)
	if not request:
		return _show_message(_("Payment link not found"), _("This payment link is not valid."), "red", 404)

	try:
		status, _stored = sync_integration_request(request.name)
	except AladError as e:
		frappe.log_error(title="Alad status check failed", message=str(e))
		status = QUEUED

	if status == COMPLETED:
		return _redirect(_success_url(request.name))
	if status == CANCELLED:
		return _redirect(get_url("/payment-cancel"))
	if status == FAILED:
		return _redirect(get_url("/payment-failed"))
	return _show_message(
		_("Confirming your payment"),
		_(
			"We have not received confirmation of your payment yet. If you paid, it will be recorded"
			" automatically within a few minutes. <a href='{0}'>Check again</a>"
		).format(get_url("/api/method/alad_payments.api.callback?" + urlencode({"token": request.name}))),
		"blue",
	)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def webhook(**kwargs):
	"""Alad notifies this endpoint when a checkout session changes status."""
	try:
		data = json.loads(frappe.request.get_data(as_text=True) or "{}")
	except ValueError:
		data = None
	if not isinstance(data, dict):
		frappe.local.response.http_status_code = 400
		return {"error": "invalid payload"}

	name = _find_integration_request(data)
	if not name:
		return {"status": "ignored"}
	try:
		status, _stored = sync_integration_request(name)
	except AladError as e:
		frappe.log_error(title="Alad webhook: status check failed", message=str(e))
		frappe.local.response.http_status_code = 503  # Alad retries later.
		return {"error": "temporary failure"}
	return {"status": status}


def sync_integration_request(name: str) -> tuple[str, dict]:
	"""Fetch the Alad checkout for this Integration Request and apply its status.

	When the checkout is paid in full, the request is marked Completed and the referenced document
	(e.g. the Payment Request) is authorized, exactly once.

	:return: The Integration Request status and its stored Alad checkout data.
	:raise AladError: If the Alad API cannot be reached.
	"""
	request = frappe.get_doc("Integration Request", name, for_update=True)
	stored = _loads(request.output)
	if request.status == COMPLETED:
		return COMPLETED, stored

	reference = stored.get("order_id") or stored.get("token")
	if not reference:
		return request.status or QUEUED, stored

	checkout = _get_settings().get_client().get_checkout(reference)
	if checkout["order_id"] and reference not in (checkout["order_id"], checkout["token"]):
		raise AladError("The Alad API returned a different checkout session.")

	data = _loads(request.data)
	status = checkout["status"]
	if status in PAID_STATUSES:
		expected_currency = (data.get("currency") or "ETB").upper()
		currency_matches = (checkout["currency"] or expected_currency) == expected_currency
		amount_matches = flt(checkout["amount"], 2) == flt(data.get("amount"), 2)
		if not (currency_matches and amount_matches):
			_update(
				request,
				FAILED,
				error=f"Alad reported {checkout['amount']} {checkout['currency']} paid, expected"
				f" {data.get('amount')} {expected_currency}.",
			)
			return FAILED, stored
		stored.update(
			payment_method=checkout["payment_method"], payment_reference=checkout["payment_reference"]
		)
		_update(request, COMPLETED, output=stored)
		_authorize_reference(data)
		frappe.db.commit()
		return COMPLETED, stored

	if status in CANCELLED_STATUSES:
		new_status = CANCELLED
	elif status in FAILED_STATUSES:
		new_status = FAILED
	else:
		new_status = QUEUED
	if new_status != request.status:
		_update(request, new_status)
	return new_status, stored


def _create_checkout(name: str) -> str:
	request = frappe.get_doc("Integration Request", name, for_update=True)
	data = _loads(request.data)
	settings = _get_settings()
	amount = flt(data.get("amount"), 2)
	return_url = get_url("/api/method/alad_payments.api.callback?" + urlencode({"token": name}))
	payload = {
		"amount": amount,
		"items": [
			{
				"name": data.get("description") or data.get("title") or data.get("order_id") or name,
				"quantity": 1,
				"price": amount,
			}
		],
		"success_url": return_url,
		"failure_url": return_url,
		"cancel_url": return_url,
		"callback_url": settings.webhook_url,
		# A new nonce per checkout: an expired session must not block a new attempt.
		"nonce": f"{name}:{frappe.generate_hash(length=8)}",
		"expires_minutes": cint(settings.expires_minutes) or None,
		"name": data.get("payer_name"),
		"email": data.get("payer_email") if "@" in (data.get("payer_email") or "") else None,
		"metadata": {
			"source": "frappe",
			"integration_request": name,
			"reference_doctype": data.get("reference_doctype"),
			"reference_docname": data.get("reference_docname"),
		},
	}
	payload = {key: value for key, value in payload.items() if value not in (None, "")}

	checkout = settings.get_client().create_checkout(payload)
	stored = {"order_id": checkout["order_id"], "token": checkout["token"], "pay_url": checkout["pay_url"]}
	_update(request, QUEUED, output=stored, request_id=checkout["order_id"] or checkout["token"])
	frappe.db.commit()
	return checkout["pay_url"]


def _authorize_reference(data: dict):
	"""Tell the referenced document (e.g. Payment Request) that it has been paid."""
	doctype, docname = data.get("reference_doctype"), data.get("reference_docname")
	if not (doctype and docname):
		return
	user = frappe.session.user
	try:
		frappe.set_user("Administrator")
		frappe.get_doc(doctype, docname).run_method("on_payment_authorized", COMPLETED)
	finally:
		frappe.set_user(user)


def _find_integration_request(data: dict) -> str | None:
	metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
	candidates = [metadata.get("integration_request")]
	if isinstance(data.get("nonce"), str):
		candidates.append(data["nonce"].split(":", 1)[0])
	for name in candidates:
		if isinstance(name, str) and name and _get_integration_request(name):
			return name

	for key in ("order_id", "sessionId", "token"):
		value = data.get(key)
		if isinstance(value, str) and value:
			name = frappe.db.get_value(
				"Integration Request", {"integration_request_service": GATEWAY, "request_id": value}
			)
			if name:
				return name
	return None


def _get_integration_request(name):
	if not isinstance(name, str) or not name:
		return None
	request = frappe.db.get_value(
		"Integration Request", name, ["name", "integration_request_service"], as_dict=True
	)
	if not request or request.integration_request_service != GATEWAY:
		return None
	return request


def _update(request, status: str, output: dict | None = None, error: str | None = None, **values):
	values["status"] = status
	if output is not None:
		values["output"] = json.dumps(output)
	if error is not None:
		values["error"] = error
	request.db_set(values, update_modified=True)


def _success_url(name: str) -> str:
	data = _loads(frappe.db.get_value("Integration Request", name, "data"))
	return get_url(
		"/payment-success?"
		+ urlencode(
			{"doctype": data.get("reference_doctype") or "", "docname": data.get("reference_docname") or ""}
		)
	)


def _get_settings():
	return frappe.get_cached_doc("Alad Settings")


def _loads(value) -> dict:
	if isinstance(value, dict):
		return value
	try:
		parsed = json.loads(value or "{}")
	except ValueError:
		return {}
	return parsed if isinstance(parsed, dict) else {}


def _redirect(url: str):
	frappe.local.response["type"] = "redirect"
	frappe.local.response["location"] = url


def _show_message(title: str, message: str, color: str, status_code: int | None = None):
	frappe.respond_as_web_page(title, message, indicator_color=color, http_status_code=status_code)
