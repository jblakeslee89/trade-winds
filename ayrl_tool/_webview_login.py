"""
Webview login helper for CBS Sports.

Launched as a subprocess by scraper.session_from_webview().
Opens a pywebview window to the CBS login page, waits for the user to
log in, captures the cookies, and prints them to stdout.
"""
import sys

import webview

LOGIN_URL = "https://www.cbssports.com/login"
LEAGUE_BASE = "https://ayrl.baseball.cbssports.com"
XURL = f"{LEAGUE_BASE}/home"


def main() -> None:
    login_url = (
        f"{LOGIN_URL}"
        f"?product_abbrev=mgmt"
        f"&xurl=https%3A%2F%2Fayrl.baseball.cbssports.com%2Fhome"
        f"&master_product=41271"
    )

    captured: list[str] = []

    def _on_loaded(window: webview.Window) -> None:
        url = window.get_current_url() or ""
        if LEAGUE_BASE in url and "/login" not in url:
            try:
                raw = window.evaluate_js("document.cookie")
                if raw:
                    captured.append(raw)
                    window.destroy()
            except Exception:
                pass

    window = webview.create_window(
        "CBS Sports Login",
        login_url,
        width=520,
        height=700,
    )
    window.events.loaded += _on_loaded
    webview.start()

    if captured:
        print(captured[0], end="")
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
