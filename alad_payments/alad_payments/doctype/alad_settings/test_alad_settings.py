# Copyright (c) 2026, Alad and contributors
# For license information, please see license.txt

import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe

try:  # Frappe v16
	from frappe.tests import IntegrationTestCase as TestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as TestCase

from alad_payments import api
from alad_payments.client import AladClient, AladError

CREATED = {
	"order_id": "LK100",
	"token": "tok_100",
	"status": "pending",
	"amount": 250.0,
	"currency": "ETB",
	"payment_method": "",
	"payment_reference": "",
	"pay_url": "https://pay.alad.et/LK100",
}


def checkout(status, amount=250.0, order_id="LK100", **extra):
	return {**CREATED, "status": status, "amount": amount, "order_id": order_id, "pay_url": "", **extra}


class TestAladSettings(TestCase):
	def setUp(self):
		super().setUp()
		# The code under test commits; keep everything inside the test transaction.
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)

		settings = frappe.get_single("Alad Settings")
		settings.api_key = "lk_test_key"
		settings.api_url = "https://api.alad.test"
		settings.expires_minutes = 30
		with patch.object(AladClient, "status", return_value={"ok": True}):
			settings.save()
		self.settings = frappe.get_single("Alad Settings")

	def make_request(self, **overrides):
		self.todo = frappe.get_doc({"doctype": "ToDo", "description": "Alad test"}).insert()
		kwargs = {
			"amount": 250.0,
			"title": "Test Company",
			"description": "Payment Request for SO-0001",
			"reference_doctype": "ToDo",
			"reference_docname": self.todo.name,
			"payer_email": "payer@example.com",
			"payer_name": "Abebe Kebede",
			"order_id": "PR-0001",
			"currency": "ETB",
			"payment_gateway": "Alad",
		}
		kwargs.update(overrides)
		url = self.settings.get_payment_url(**kwargs)
		token = parse_qs(urlsplit(url).query)["token"][0]
		return url, token

	def create_checkout(self, token):
		with patch.object(AladClient, "create_checkout", return_value=dict(CREATED)) as create:
			api.pay(token)
		return create

	# --- settings ---------------------------------------------------------------------------

	def test_saving_settings_creates_payment_gateway(self):
		self.assertTrue(frappe.db.exists("Payment Gateway", "Alad"))

	def test_invalid_api_key_is_rejected(self):
		settings = frappe.get_single("Alad Settings")
		settings.api_key = "lk_wrong"
		with patch.object(AladClient, "status", side_effect=AladError("invalid api key", 401)):
			self.assertRaises(frappe.ValidationError, settings.save)

	def test_only_etb_is_accepted(self):
		self.settings.validate_transaction_currency("ETB")
		self.assertRaises(frappe.ValidationError, self.settings.validate_transaction_currency, "USD")

	def test_payment_url_points_to_pay_endpoint(self):
		url, token = self.make_request()
		self.assertIn("/api/method/alad_payments.api.pay?token=", url)
		request = frappe.get_doc("Integration Request", token)
		self.assertEqual(request.integration_request_service, "Alad")
		self.assertEqual(request.reference_doctype, "ToDo")
		self.assertEqual(request.reference_docname, self.todo.name)

	# --- pay ---------------------------------------------------------------------------------

	def test_pay_creates_checkout_and_redirects(self):
		_url, token = self.make_request()
		create = self.create_checkout(token)

		payload = create.call_args.args[0]
		self.assertEqual(payload["amount"], 250.0)
		self.assertEqual(payload["metadata"]["integration_request"], token)
		self.assertEqual(payload["metadata"]["reference_docname"], self.todo.name)
		self.assertTrue(payload["nonce"].startswith(token + ":"))
		self.assertEqual(payload["expires_minutes"], 30)
		self.assertTrue(payload["callback_url"].endswith("/api/method/alad_payments.api.webhook"))
		self.assertIn("alad_payments.api.callback?token=" + token, payload["success_url"])
		self.assertEqual(frappe.local.response["location"], "https://pay.alad.et/LK100")
		self.assertEqual(frappe.db.get_value("Integration Request", token, "request_id"), "LK100")

	def test_pay_reuses_open_checkout(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		with (
			patch.object(AladClient, "get_checkout", return_value=checkout("pending")),
			patch.object(AladClient, "create_checkout") as create,
		):
			api.pay(token)
		create.assert_not_called()
		self.assertEqual(frappe.local.response["location"], "https://pay.alad.et/LK100")

	def test_pay_replaces_expired_checkout(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		with (
			patch.object(AladClient, "get_checkout", return_value=checkout("expired")),
			patch.object(
				AladClient, "create_checkout", return_value={**CREATED, "pay_url": "https://pay.alad.et/LK2"}
			) as create,
		):
			api.pay(token)
		create.assert_called_once()
		self.assertEqual(frappe.local.response["location"], "https://pay.alad.et/LK2")

	def test_pay_rejects_unknown_token(self):
		with patch.object(AladClient, "create_checkout") as create:
			api.pay("not-a-request")
		create.assert_not_called()

	# --- callback / webhook ------------------------------------------------------------------

	def test_paid_checkout_authorizes_reference_once(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		paid = checkout("paid", payment_method="telebirr", payment_reference="CH123")
		with (
			patch.object(AladClient, "get_checkout", return_value=paid),
			patch.object(api, "_authorize_reference") as authorize,
		):
			api.callback(token)
			api.callback(token)  # The payer reloads the page.
		authorize.assert_called_once()
		self.assertEqual(authorize.call_args.args[0]["reference_docname"], self.todo.name)
		self.assertEqual(frappe.db.get_value("Integration Request", token, "status"), "Completed")
		self.assertIn(
			f"/payment-success?doctype=ToDo&docname={self.todo.name}", frappe.local.response["location"]
		)

	def test_underpaid_checkout_is_not_authorized(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		with (
			patch.object(AladClient, "get_checkout", return_value=checkout("paid", amount=200)),
			patch.object(api, "_authorize_reference") as authorize,
		):
			api.callback(token)
		authorize.assert_not_called()
		self.assertEqual(frappe.db.get_value("Integration Request", token, "status"), "Failed")

	def test_cancelled_checkout_redirects_to_cancel_page(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		with patch.object(AladClient, "get_checkout", return_value=checkout("cancelled")):
			api.callback(token)
		self.assertEqual(frappe.db.get_value("Integration Request", token, "status"), "Cancelled")
		self.assertTrue(frappe.local.response["location"].endswith("/payment-cancel"))

	def test_mismatched_session_is_rejected(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		with patch.object(AladClient, "get_checkout", return_value=checkout("paid", order_id="LK999")):
			self.assertRaises(AladError, api.sync_integration_request, token)

	def call_webhook(self, payload):
		body = payload if isinstance(payload, str) else json.dumps(payload)
		previous = getattr(frappe.local, "request", None)
		frappe.local.request = SimpleNamespace(get_data=lambda as_text=False: body)
		try:
			return api.webhook()
		finally:
			frappe.local.request = previous

	def test_webhook_payload_is_not_trusted(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		with (
			patch.object(AladClient, "get_checkout", return_value=checkout("pending")),
			patch.object(api, "_authorize_reference") as authorize,
		):
			result = self.call_webhook(
				{"order_id": "LK100", "status": "paid", "metadata": {"integration_request": token}}
			)
		authorize.assert_not_called()
		self.assertEqual(result, {"status": "Queued"})

	def test_webhook_finds_request_by_order_id(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		with (
			patch.object(AladClient, "get_checkout", return_value=checkout("paid")),
			patch.object(api, "_authorize_reference") as authorize,
		):
			result = self.call_webhook({"order_id": "LK100", "status": "paid"})
		authorize.assert_called_once()
		self.assertEqual(result, {"status": "Completed"})

	def test_webhook_asks_for_retry_when_api_is_down(self):
		_url, token = self.make_request()
		self.create_checkout(token)
		with patch.object(AladClient, "get_checkout", side_effect=AladError("down")):
			self.call_webhook({"nonce": token + ":abc"})
		self.assertEqual(frappe.local.response.http_status_code, 503)
		frappe.local.response.http_status_code = 200

	def test_webhook_ignores_unknown_and_invalid_payloads(self):
		with patch.object(AladClient, "get_checkout") as get_checkout:
			self.assertEqual(self.call_webhook({"order_id": "NOPE"}), {"status": "ignored"})
			self.call_webhook("not json")
		get_checkout.assert_not_called()
		self.assertEqual(frappe.local.response.http_status_code, 400)
		frappe.local.response.http_status_code = 200
