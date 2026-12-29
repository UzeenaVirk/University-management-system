document.addEventListener("DOMContentLoaded", function () {
    // 1. Mobile Sidebar Toggle
    const menuToggle = document.getElementById("menuToggle");
    const sidebar = document.getElementById("sidebar");
    const sidebarOverlay = document.getElementById("sidebarOverlay");

    if (menuToggle && sidebar && sidebarOverlay) {
        menuToggle.addEventListener("click", function () {
            sidebar.classList.toggle("open");
            sidebarOverlay.classList.toggle("open");
        });

        sidebarOverlay.addEventListener("click", function () {
            sidebar.classList.remove("open");
            sidebarOverlay.classList.remove("open");
        });
    }

    // 2. Delete Confirmation Dialogs
    const deleteForms = document.querySelectorAll("form[data-confirm]");
    deleteForms.forEach(function (form) {
        form.addEventListener("submit", function (event) {
            const message = form.getAttribute("data-confirm") || "Are you sure you want to delete this record?";
            if (!window.confirm(message)) {
                event.preventDefault();
            }
        });
    });

    // 3. Dismissible Flash Alerts
    const closeButtons = document.querySelectorAll(".alert-close");
    closeButtons.forEach(function (btn) {
        btn.addEventListener("click", function () {
            const alertBox = btn.closest(".alert");
            if (alertBox) {
                alertBox.remove();
            }
        });
    });

    // 4. Basic Client-Side Required Field Validation Highlight
    const validatedForms = document.querySelectorAll("form.needs-validation");
    validatedForms.forEach(function (form) {
        const fields = form.querySelectorAll("[required]");
        fields.forEach(function (field) {
            field.addEventListener("input", function () {
                if (field.value.trim()) {
                    field.classList.remove("is-invalid");
                }
            });
            field.addEventListener("change", function () {
                if (field.value.trim()) {
                    field.classList.remove("is-invalid");
                }
            });
        });

        form.addEventListener("submit", function (event) {
            let hasError = false;
            fields.forEach(function (field) {
                const value = field.value.trim();
                if (!value) {
                    field.classList.add("is-invalid");
                    hasError = true;
                } else {
                    field.classList.remove("is-invalid");
                }
            });

            if (hasError) {
                event.preventDefault();
            }
        });
    });

    // 5. Login Role Tabs Switcher
    const roleTabs = document.querySelectorAll("[data-role-tab]");
    const roleInput = document.getElementById("loginRoleInput");
    const identifierLabel = document.getElementById("identifierLabel");
    const identifierInput = document.getElementById("username");
    const loginSubtitle = document.getElementById("loginSubtitle");

    const roleMeta = {
        admin: {
            label: "Admin Username",
            placeholder: "Enter admin username (e.g. admin)",
            subtitle: "Sign in to access the administration portal",
        },
        teacher: {
            label: "Teacher Email",
            placeholder: "Enter teacher email (e.g. ayesha.rahman@university.edu)",
            subtitle: "Sign in to access your Teacher LMS portal",
        },
        student: {
            label: "Student Email",
            placeholder: "Enter student email (e.g. ali.hassan@university.edu)",
            subtitle: "Sign in to access your Student LMS portal",
        },
    };

    function activateRole(role) {
        if (!roleMeta[role]) return;
        roleTabs.forEach(function (tab) {
            const isMatch = tab.getAttribute("data-role-tab") === role;
            tab.classList.toggle("active", isMatch);
            tab.setAttribute("aria-selected", isMatch ? "true" : "false");
        });
        if (roleInput) roleInput.value = role;
        if (identifierLabel) identifierLabel.textContent = roleMeta[role].label;
        if (identifierInput) identifierInput.placeholder = roleMeta[role].placeholder;
        if (loginSubtitle) loginSubtitle.textContent = roleMeta[role].subtitle;
    }

    if (roleTabs.length > 0) {
        roleTabs.forEach(function (tab) {
            tab.addEventListener("click", function () {
                activateRole(tab.getAttribute("data-role-tab"));
            });
        });
    }

    // 6. Demo Credential Quick-Fill Buttons
    const fillButtons = document.querySelectorAll("[data-fill-role]");
    fillButtons.forEach(function (btn) {
        btn.addEventListener("click", function () {
            const role = btn.getAttribute("data-fill-role");
            const user = btn.getAttribute("data-fill-user");
            const pass = btn.getAttribute("data-fill-pass");
            activateRole(role);
            if (identifierInput) identifierInput.value = user;
            const passInput = document.getElementById("password");
            if (passInput) passInput.value = pass;
        });
    });

    // 7. Teacher Bulk Attendance Quick-Mark Buttons
    const markAllButtons = document.querySelectorAll("[data-mark-all]");
    markAllButtons.forEach(function (btn) {
        btn.addEventListener("click", function () {
            const targetStatus = btn.getAttribute("data-mark-all");
            const radios = document.querySelectorAll(
                'input[type="radio"][data-att-status="' + targetStatus + '"]'
            );
            radios.forEach(function (radio) {
                radio.checked = true;
            });
        });
    });
});
