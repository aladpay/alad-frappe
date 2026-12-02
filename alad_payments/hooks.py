app_name = "alad_payments"
app_title = "Alad Payments"
app_publisher = "Alad"
app_description = "Alad payment gateway for Frappe and ERPNext: Telebirr, CBE and Ethiopian bank payments"
app_email = "support@alad.et"
app_license = "mit"
app_logo_url = "/assets/alad_payments/alad.png"

required_apps = ["frappe/payments"]

# Remove the Alad Payment Gateway (and its ERPNext account) when the app is uninstalled.
before_uninstall = "alad_payments.install.before_uninstall"
