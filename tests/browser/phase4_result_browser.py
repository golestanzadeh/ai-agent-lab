"""Opt-in synthetic Chromium test; run with PYTHONPATH=src python this-file."""
from copy import deepcopy
import os
from pathlib import Path
from unittest import TestCase, main
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from agent_lab.ui_dashboard import DashboardCase, create_dashboard_app


BASE = "http://127.0.0.1:8766"
CASE = "CASE-SYNTHETIC-A"
YEAR = 2025
RUN = "RUN-CASE-PROJECTION-" + "A" * 32
NAV = "RUN-NAVIGATION-ONLY"
READ = "/cases/analysis/verified-results"
RECOVERY = Path("src/agent_lab/ui_static/analysis_recovery.js")

FIXTURE = {
    "case_id": CASE, "tax_year": YEAR, "result": {
        "run_id": RUN, "source_bindings": ["sha256:" + "a" * 64],
        "payload": {
            "case_id": CASE, "tax_year": YEAR,
            "acceptance": "VERIFIED_SUBTOTALS_NOT_FINAL_TAX_ACCEPTANCE",
            "csv": dict(source_sha256="b" * 64, row_count=2, credits="10.00",
                        debits="3.00", net="7.00", status="VERIFIED"),
            "subtotals": {"employment_income_component_using_allowance": "123.45"},
            "conditional": {"section35a_potential_credit_if_year_payment_and_eligibility_proved": "1.20"},
            "links": [{"document_id": "SYNTH-DOC", "page": 1, "row_id": "SYNTH-ROW", "amount": "3.00"}],
            "questions": [{"fa-IR": "پرسش نمونه <em>متن</em>", "de-DE": "Testfrage <em>Text</em>"}],
            "spouse_payroll": {"zv_brutto_year_to_date": "37.00", "bank_payment_count": 1},
        },
    },
}


class ResultBrowser(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_BIN", "/usr/bin/chromium")
        )
        cls.addClassCleanup(cls.browser.close)
        print(f"Chromium {cls.browser.version}", flush=True)

    def setUp(self):
        self.body = deepcopy(FIXTURE)
        self.http_status = 200
        self.special = None
        self.calls = []
        self.unexpected = []
        self.app = TestClient(create_dashboard_app(read_cases=lambda: (
            DashboardCase(CASE, YEAR, "ACTIVE"),
            DashboardCase("CASE-SYNTHETIC-B", 2026, "ACTIVE"),
        )), base_url=BASE)
        self.addCleanup(self.app.close)
        self.page = self.browser.new_page()
        self.page.set_default_timeout(4000)
        self.addCleanup(self.page.close)
        self.page.add_init_script("""window.readRequests=[];
          const realFetch=window.fetch;
          window.fetch=(url,options)=>{
            window.readRequests.push({url:String(url),...options});
            return realFetch(url,options);
          };""")
        self.page.route("**/*", self.intercept)

    def intercept(self, route):
        url = urlsplit(route.request.url)
        path = url.path
        self.calls.append((route.request.method, path, parse_qs(url.query)))
        if f"{url.scheme}://{url.netloc}" != BASE or route.request.method != "GET":
            self.unexpected.append((route.request.method, route.request.url))
            route.abort()
        elif path == READ:
            if self.special == "network":
                route.abort()
            elif self.special == "redirect":
                route.fulfill(status=302, headers={"location": "/must-not-follow"})
            elif self.special == "malformed":
                route.fulfill(status=200, content_type="application/json", body="{")
            else:
                route.fulfill(status=self.http_status, json=self.body)
        elif path == "/cases/analysis/progress":
            row = {
                "document_id": "SYNTH-DOC", "filename": "synthetic.pdf",
                "processing_status": "HUMAN_REVIEW_REQUIRED", "run_id": "RUN-DOC",
                "sha256": "c" * 64, "diagnostic": None,
                "extraction_payload": {"fields": [
                    {"name": "sample_field", "value": "synthetic value", "page": 1, "evidence": "synthetic evidence"},
                ]},
            }
            route.fulfill(json=dict(case_id=CASE, tax_year=YEAR, documents=[row], history=[],
                                    completed=1, failed=0, active=False))
        elif path == "/cases/analysis/readiness":
            route.fulfill(json=dict(case_id=CASE, tax_year=YEAR, inventory_verified=True,
                                    document_types={}, documents_count=0, analysis_command_version=1))
        elif path == "/" or path.startswith("/static/") or path == "/health":
            response = self.app.get(url.path + ("?" + url.query if url.query else ""))
            route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)
        else:
            self.unexpected.append(("GET", route.request.url))
            route.abort()

    def open(self, lang="de-DE", tab="result", case_id=CASE):
        scope = {"tab": tab, "lang": lang, "run_id": NAV}
        if case_id is not None:
            scope["case_id"] = case_id
        response = self.page.goto(BASE + "/?" + urlencode(scope))
        assert response is not None
        return response.status

    def result(self, state):
        result = self.page.locator("#case-result-projection")
        expect(result).to_have_attribute("data-state", state)
        return result

    def only_result_get(self):
        api = [(method, path, query) for method, path, query in self.calls if path.startswith("/cases/")]
        self.assertEqual(api, [("GET", READ, {"case_id": [CASE], "tax_year": [str(YEAR)]})])
        self.assertEqual(self.unexpected, [])

    def test_partial_both_languages_scope_run_and_safe_text(self):
        for lang, direction, notice, question, label in [
            ("fa-IR", "rtl", "نتیجهٔ جزئی", "پرسش نمونه <em>متن</em>", "اجرای منبع نتیجه"),
            ("de-DE", "ltr", "Teilergebnis", "Testfrage <em>Text</em>", "Quelllauf des Ergebnisses"),
        ]:
            with self.subTest(lang=lang):
                self.calls.clear()
                self.assertEqual(self.open(lang), 200)
                result = self.result("partial")
                expect(self.page.locator("html")).to_have_attribute("dir", direction)
                expect(result.get_by_role("status")).to_contain_text(notice)
                expect(result.locator("[data-projection-run]")).to_have_text(RUN)
                expect(result).to_contain_text(label)
                expect(result).not_to_contain_text(NAV)
                expect(result).to_contain_text(question)
                expect(result.locator("em")).to_have_count(0)
                for visible in ("123.45", "7.00", "37.00"):
                    expect(result).to_contain_text(visible)
                self.assertEqual(result.locator("details").count(), 2)
                expect(result.locator("details").nth(0)).to_contain_text("1.20")
                expect(result.locator("details").nth(1)).to_contain_text("SYNTH-ROW")
                self.only_result_get()
                options, = self.page.evaluate("window.readRequests")
                for key, value in {"method": "GET", "credentials": "same-origin", "cache": "no-store",
                                   "mode": "same-origin", "redirect": "error"}.items():
                    self.assertEqual(options[key], value)

    def test_loading_then_empty(self):
        self.body["result"] = None
        # Hold the GET while the actual page and module finish loading.
        held = []
        self.page.route("**/cases/analysis/verified-results?*", lambda route: held.append(route))
        self.page.goto(BASE + "/?" + urlencode(dict(tab="result", case_id=CASE, lang="de-DE")),
                       wait_until="domcontentloaded")
        self.result("loading")
        if not held:
            self.page.wait_for_function("window.readRequests.length === 1")
        self.assertEqual(len(held), 1)
        self.intercept(held[0])
        expect(self.result("empty").get_by_role("status")).to_contain_text("kein geprüftes Ergebnis")
        self.only_result_get()

    def test_denied_unavailable_and_redirect_do_not_fall_back(self):
        for code, special, expected in [(401,None,"denied"), (403,None,"denied"),
                                         (409,None,"unavailable"), (503,None,"unavailable"),
                                         (200,"network","unavailable"), (200,"redirect","unavailable")]:
            with self.subTest(code=code, special=special):
                self.calls.clear()
                self.http_status, self.special = code, special
                self.open()
                expect(self.result(expected).locator("[data-projection-content]")).to_be_empty()
                self.only_result_get()

    def test_scope_schema_and_acceptance_fail_closed(self):
        cases = [
            ((), "case_id", "CASE-SYNTHETIC-B"),
            ((), "tax_year", 2026),
            (("result", "payload"), "case_id", "CASE-SYNTHETIC-B"),
            (("result", "payload"), "tax_year", 2026),
            (("result", "payload"), "acceptance", "FINAL_TAX_ACCEPTED"),
            (("result", "payload"), "links", [{}]),
            (("result", "payload", "csv"), "net", "not-a-number"),
            (("result",), "run_id", None),
            (("result",), "source_bindings", []),
            ((), "result", []),
        ]
        for keys, field, value in cases:
            with self.subTest(keys=keys, field=field):
                self.calls.clear()
                self.body = deepcopy(FIXTURE)
                obj = self.body
                for key in keys:
                    obj = obj[key]
                obj[field] = value
                self.open()
                expect(self.result("invalid").locator("[data-projection-content]")).to_be_empty()
                self.only_result_get()
        self.calls.clear()
        self.special = "malformed"
        self.open()
        self.result("invalid")
        self.only_result_get()

    def test_no_scope_and_unknown_case_never_fetch_projection(self):
        self.assertEqual(self.open(case_id=None), 200)
        expect(self.page.locator("#case-result-projection")).to_have_count(0)
        self.assertEqual(self.open(case_id="CASE-NOT-IN-REGISTRY"), 404)
        self.assertFalse(any(path.startswith("/cases/") for _, path, _ in self.calls))
        self.assertEqual(self.unexpected, [])

    def test_analysis_keeps_document_rendering_and_legacy_projection(self):
        self.open(tab="analysis")
        panel = self.page.locator("#analysis-readiness")
        expect(panel.get_by_role("heading", name="synthetic.pdf")).to_be_visible()
        expect(panel.get_by_text("synthetic value")).to_be_visible()
        verified = panel.locator("#verified-case-results")
        expect(verified).to_contain_text(RUN)
        recovery = panel.locator("#document-recovery")
        script = RECOVERY.read_text(encoding="utf-8")
        for area, name in [(verified, "verified"), (recovery, "area")]:
            self.assertEqual(area.evaluate("(el) => el.hidden"), f"{name}.hidden=true" in script)
        expect(self.page.locator("#case-result-projection")).to_have_count(0)
        self.assertEqual(self.unexpected, [])
        self.assertFalse(any(path in {"/cases/analysis/execute", "/cases/analysis/retry/prepare",
                                      "/cases/analysis/retry/approve"} for _, path, _ in self.calls))


if __name__ == "__main__":
    main(verbosity=2)
