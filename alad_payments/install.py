import frappe

GATEWAY = "Alad"


def before_uninstall():
	"""Remove the Alad Payment Gateway (and ERPNext's gateway account, if any)."""
	if frappe.db.exists("DocType", "Payment Gateway Account"):
		for name in frappe.get_all("Payment Gateway Account", {"payment_gateway": GATEWAY}, pluck="name"):
			frappe.delete_doc("Payment Gateway Account", name, ignore_permissions=True, force=True)
	if frappe.db.exists("Payment Gateway", GATEWAY):
		frappe.delete_doc("Payment Gateway", GATEWAY, ignore_permissions=True, force=True)
