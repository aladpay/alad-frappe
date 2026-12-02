# Copyright (c) 2026, Alad and contributors
# For license information, please see license.txt

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.integrations.utils import create_request_log
from frappe.model.document import Document
from frappe.utils import call_hook_method, get_url

from alad_payments.client import DEFAULT_API_URL, AladClient, AladError

GATEWAY = "Alad"
SUPPORTED_CURRENCIES = ("ETB",)


class AladSettings(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		api_key: DF.Password
		api_url: DF.Data | None
		expires_minutes: DF.Int
		webhook_url: DF.Data | None
	# end: auto-generated types

	supported_currencies = SUPPORTED_CURRENCIES

	@property
	def webhook_url(self):
		return get_url("/api/method/alad_payments.api.webhook")

	def validate(self):
		from payments.utils import create_payment_gateway

		create_payment_gateway(GATEWAY)
		# ERPNext hooks this to create the Payment Gateway Account.
		call_hook_method("payment_gateway_enabled", gateway=GATEWAY)
		if not self.flags.ignore_credential_check:
			self.validate_credentials()

	def validate_credentials(self):
		try:
			self.get_client().status()
		except AladError as e:
			frappe.throw(_("Could not connect to Alad with this API key: {0}").format(str(e)))

	def get_client(self) -> AladClient:
		return AladClient(
			self.get_password("api_key", raise_exception=False) or "", self.api_url or DEFAULT_API_URL
		)

	def validate_transaction_currency(self, currency):
		if currency not in self.supported_currencies:
			frappe.throw(
				_(
					"Please select another payment method. Alad does not support transactions in currency '{0}'"
				).format(currency)
			)

	def get_payment_url(self, **kwargs):
		"""Return the URL the payer opens to pay. Called by ERPNext's Payment Request (and the
		Payments app checkout) with amount, title, description, reference_doctype,
		reference_docname, payer_email, payer_name, order_id and currency.

		The Alad checkout itself is created when the payer opens the link, so a link that was
		emailed days ago still leads to a fresh payment page.
		"""
		self.validate_transaction_currency(kwargs.get("currency"))
		integration_request = create_request_log(kwargs, service_name=GATEWAY)
		return get_url("/api/method/alad_payments.api.pay?" + urlencode({"token": integration_request.name}))
