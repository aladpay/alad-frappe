// Copyright (c) 2026, Alad and contributors
// For license information, please see license.txt

frappe.ui.form.on("Alad Settings", {
	refresh(frm) {
		frm.set_intro(
			__(
				"Alad lets customers pay with Telebirr, CBE and other Ethiopian banks and wallets. Only ETB is supported."
			)
		);
	},
});
