"""Minimal client for the Alad API."""

from urllib.parse import quote

import requests

from alad_payments import __version__

DEFAULT_API_URL = "https://api.alad.et"
PAID_STATUSES = ("paid", "completed")
CANCELLED_STATUSES = ("cancelled", "canceled", "expired")
FAILED_STATUSES = ("failed",)


class AladError(Exception):
	def __init__(self, message: str, status_code: int = 0):
		super().__init__(message)
		self.status_code = status_code


def _first_str(data: dict, *keys: str) -> str:
	for key in keys:
		value = data.get(key)
		if isinstance(value, str) and value:
			return value
	return ""


def _first_number(data: dict, *keys: str) -> float:
	for key in keys:
		value = data.get(key)
		if isinstance(value, int | float) and not isinstance(value, bool):
			return float(value)
	return 0.0


def normalize_checkout(data) -> dict:
	"""Map the field spellings used across Alad endpoints onto one shape."""
	data = data if isinstance(data, dict) else {}
	return {
		"order_id": _first_str(data, "order_id", "sessionId", "session_id"),
		"token": _first_str(data, "token"),
		"status": _first_str(data, "status").lower(),
		"amount": _first_number(data, "amount", "totalAmount", "total_amount"),
		"currency": _first_str(data, "currency").upper(),
		"payment_method": _first_str(data, "payment_method"),
		"payment_reference": _first_str(data, "payment_reference"),
		"pay_url": _first_str(data, "pay_url", "paymentUrl", "payment_url"),
	}


class AladClient:
	def __init__(self, api_key: str, api_url: str | None = None, timeout: int = 30):
		if not api_key:
			raise AladError("An Alad API key is required.")
		self.api_key = api_key
		self.api_url = (api_url or DEFAULT_API_URL).rstrip("/")
		self.timeout = timeout

	def request(self, method: str, path: str, payload: dict | None = None) -> dict:
		headers = {
			"Authorization": f"Bearer {self.api_key}",
			"Accept": "application/json",
			"User-Agent": f"alad-frappe/{__version__}",
		}
		try:
			response = requests.request(
				method, self.api_url + path, json=payload, headers=headers, timeout=self.timeout
			)
		except requests.RequestException as e:
			raise AladError(f"Could not reach the Alad API: {e}") from e

		try:
			content = response.json()
		except ValueError:
			content = {}
		if not isinstance(content, dict):
			content = {}
		if not response.ok:
			message = _first_str(content, "msg", "error", "message") or f"HTTP {response.status_code}"
			raise AladError(message, response.status_code)
		return content

	def status(self) -> dict:
		return self.request("GET", "/api/v1/status")

	def create_checkout(self, payload: dict) -> dict:
		"""Create a checkout session and return it normalized (with `pay_url`)."""
		content = self.request("POST", "/api/v1/checkout/session", payload)
		data = dict(content.get("data") or {})
		for key in ("order_id", "pay_url"):
			if key in content and key not in data:
				data[key] = content[key]
		checkout = normalize_checkout(data)
		if not checkout["pay_url"]:
			raise AladError("The Alad API did not return a payment page.")
		return checkout

	def get_checkout(self, reference: str) -> dict:
		"""Fetch a checkout session by order id or token and return it normalized."""
		content = self.request("GET", "/api/v1/checkouts/" + quote(reference, safe=""))
		return normalize_checkout(content.get("checkout") or content.get("data") or {})
