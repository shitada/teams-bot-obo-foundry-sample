"""Playwright E2E helper for sideloading and chatting with Foundry OBO Bot in Microsoft Teams Web."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

STATE_FILE = Path(".playwright-teams-state.json")
SCREENSHOT_DIR = Path(os.environ.get("TEMP", ".")) / "teams-obo-e2e"


def log(msg: str) -> None:
    print(f"[E2E] {msg}", flush=True)


def save_shot(page, name: str) -> Path:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOT_DIR / f"{name}.png"
    try:
        page.screenshot(path=str(path), full_page=False)
        log(f"Saved screenshot: {path}")
    except Exception as exc:
        log(f"Screenshot failed ({name}): {exc}")
    return path


def wait_for_teams_ready(context, page, login_hint: str = "", timeout_sec: int = 600):
    log("Waiting for Microsoft Teams Web sign-in to complete...")
    deadline = time.time() + timeout_sec
    last_state = ""
    email_filled = False

    while time.time() < deadline:
        # Check all open pages in case login redirected/opened a new tab
        for p in list(context.pages):
            try:
                url = p.url or ""
                title = p.title() or ""
            except Exception:
                continue

            state = f"{url[:100]} | {title[:60]}"
            if state != last_state:
                log(f"Page state: {state}")
                last_state = state

            # Auto-fill login email if on Entra login screen
            if login_hint and not email_filled and "login.microsoftonline.com" in url:
                try:
                    email_input = p.locator('input[name="loginfmt"]')
                    if email_input.is_visible(timeout=500):
                        email_input.fill(login_hint)
                        p.locator('#idSIButton9').click()
                        email_filled = True
                        log(f"Auto-filled email: {login_hint} and clicked Next")
                except Exception:
                    pass

            # Auto-click "Stay signed in? -> Yes" or "Use the web app instead"
            for auto_sel in [
                'a:has-text("Use the web app instead")',
                'a:has-text("Web アプリを代わりに使用")',
                'button:has-text("Use the web app instead")',
                'button:has-text("Web アプリを代わりに使用")',
            ]:
                try:
                    loc = p.locator(auto_sel).first
                    if loc.is_visible(timeout=300):
                        loc.click()
                        log(f"Auto-clicked interstitial: {auto_sel}")
                except Exception:
                    pass

            is_teams_host = ("teams.microsoft.com" in url or "teams.cloud.microsoft" in url)
            if is_teams_host and "login.microsoftonline.com" not in url and "login.live.com" not in url:
                for selector in [
                    'button[aria-label*="Apps"]',
                    'button[aria-label*="アプリ"]',
                    '[data-tid="app-bar-wrapper"]',
                    '[data-tid="chat-list"]',
                    'button[aria-label*="Chat"]',
                    'button[aria-label*="チャット"]',
                    'nav[aria-label]',
                    '[role="navigation"]',
                ]:
                    try:
                        if p.locator(selector).first.is_visible(timeout=500):
                            log(f"Teams shell ready (matched: {selector})")
                            return p
                    except Exception:
                        pass
        time.sleep(2)
    save_shot(page, "timeout-last-screen")
    raise TimeoutError("Timed out waiting for Teams Web sign-in.")


def click_first_visible(page, selectors: list[str], timeout_ms: int = 10000) -> bool:
    deadline = time.time() + (timeout_ms / 1000.0)
    while time.time() < deadline:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=300):
                    loc.click()
                    log(f"Clicked: {sel}")
                    return True
            except Exception:
                pass
        time.sleep(0.5)
    return False


def try_upload_teams_app(page, zip_path: Path) -> bool:
    log(f"Attempting to sideload Teams app package: {zip_path}")
    if not click_first_visible(
        page,
        [
            'button[aria-label*="Apps"]',
            'button[aria-label*="アプリ"]',
            '[data-tid="app-bar-apps"]',
        ],
        timeout_ms=15000,
    ):
        log("Could not find Apps button on left rail.")
        return False

    time.sleep(2)
    if not click_first_visible(
        page,
        [
            'text="Manage your apps"',
            'text="アプリを管理"',
            'button:has-text("Manage your apps")',
            'button:has-text("アプリを管理")',
        ],
        timeout_ms=15000,
    ):
        log("Could not find 'Manage your apps' link.")
        return False

    time.sleep(2)
    # Check if Foundry OBO Bot is already installed
    try:
        if page.locator('text="Foundry OBO Bot"').first.is_visible(timeout=3000):
            log("Foundry OBO Bot already appears in installed apps! Opening it...")
            page.locator('text="Foundry OBO Bot"').first.click()
            time.sleep(2)
            click_first_visible(page, ['button:has-text("Open")', 'button:has-text("開く")'], timeout_ms=8000)
            return True
    except Exception:
        pass

    if not click_first_visible(
        page,
        [
            'button:has-text("Upload an app")',
            'button:has-text("アプリをアップロード")',
        ],
        timeout_ms=15000,
    ):
        log("Could not find 'Upload an app' button.")
        return False

    time.sleep(1)
    try:
        with page.expect_file_chooser(timeout=15000) as fc_info:
            clicked = click_first_visible(
                page,
                [
                    'text="Upload a custom app"',
                    'text="カスタム アプリをアップロード"',
                    'button:has-text("Upload a custom app")',
                    'button:has-text("カスタム アプリをアップロード")',
                ],
                timeout_ms=10000,
            )
            if not clicked:
                log("Could not find 'Upload a custom app' option.")
                return False
        fc_info.value.set_files(str(zip_path.resolve()))
        log("Selected teams-app.zip via file chooser!")
    except PlaywrightTimeoutError:
        log("File chooser did not open (custom app upload may need tenant policy or manual click).")
        return False

    time.sleep(4)
    save_shot(page, "02-after-upload")

    # Click Add / Open in app install dialog
    click_first_visible(
        page,
        [
            'button:has-text("Add")',
            'button:has-text("追加")',
        ],
        timeout_ms=20000,
    )
    time.sleep(4)
    click_first_visible(
        page,
        [
            'button:has-text("Open")',
            'button:has-text("開く")',
        ],
        timeout_ms=15000,
    )
    time.sleep(3)
    save_shot(page, "03-bot-opened")
    return True


def send_chat_and_wait_reply(page, prompt_text: str, timeout_sec: int = 90) -> str:
    log(f"Looking for chat compose box to send: {prompt_text}")
    compose_selectors = [
        '[data-tid="ckeditor"]',
        'div[role="textbox"][contenteditable="true"]',
        'div[aria-label*="Type a message"]',
        'div[aria-label*="メッセージを入力"]',
    ]
    box = None
    deadline = time.time() + 30
    while time.time() < deadline:
        for sel in compose_selectors:
            try:
                loc = page.locator(sel).last
                if loc.is_visible(timeout=500):
                    box = loc
                    break
            except Exception:
                pass
        if box is not None:
            break
        time.sleep(1)

    if box is None:
        save_shot(page, "err-no-compose-box")
        raise RuntimeError("Could not locate Teams chat compose box.")

    box.click()
    page.keyboard.type(prompt_text, delay=20)
    page.keyboard.press("Enter")
    log("Message sent! Waiting for Foundry OBO Bot response...")
    save_shot(page, "04-message-sent")

    end_time = time.time() + timeout_sec
    last_seen = ""
    while time.time() < end_time:
        try:
            body_text = page.locator("body").inner_text(timeout=2000)
            if "1060" in body_text or "使用ツール" in body_text:
                save_shot(page, "05-bot-replied")
                log("SUCCESS: Detected expected Foundry tool output (1060 / 使用ツール) in Teams chat!")
                return "1060 detected in Teams chat"
            if "サインイン" in body_text and "サインイン" not in last_seen:
                log("Detected Sign-In / OAuth card in chat (waiting for SSO or consent).")
                save_shot(page, "04b-signin-card")
                last_seen = "サインイン"
            if "エラーが発生しました" in body_text:
                save_shot(page, "05-bot-error")
                log("Detected error message from Bot in chat.")
                return "Bot returned an error message"
        except Exception:
            pass
        time.sleep(3)

    save_shot(page, "05-timeout")
    return "Timed out waiting for bot reply"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", default="teams-manifest/teams-app.zip", help="Path to Teams app zip")
    parser.add_argument(
        "--prompt",
        default="1から100までの素数の合計をPythonで計算して",
        help="Chat message to send to Foundry OBO Bot",
    )
    parser.add_argument("--login-hint", default="", help="Optional login email to pre-fill")
    parser.add_argument("--keep-open", type=int, default=15, help="Seconds to keep browser open after test")
    args = parser.parse_args()

    zip_path = Path(args.zip)
    if not zip_path.exists():
        raise FileNotFoundError(f"Teams app zip not found: {zip_path}")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="msedge",
            headless=False,
            args=["--start-maximized"],
        )
        ctx_kwargs = {"no_viewport": True}
        if STATE_FILE.exists():
            log(f"Reusing saved browser state from {STATE_FILE}")
            ctx_kwargs["storage_state"] = str(STATE_FILE)

        context = browser.new_context(**ctx_kwargs)
        page = context.new_page()
        page.bring_to_front()

        log("Opening Microsoft Teams Web in maximized private Edge context...")
        page.goto("https://teams.microsoft.com/v2/", wait_until="domcontentloaded")
        page.bring_to_front()

        page = wait_for_teams_ready(context, page, login_hint=args.login_hint, timeout_sec=600)
        context.storage_state(path=str(STATE_FILE))
        log(f"Saved session state to {STATE_FILE}")
        save_shot(page, "01-teams-signed-in")

        uploaded = try_upload_teams_app(page, zip_path)
        if not uploaded:
            log("Auto-upload step did not complete automatically. Please open Foundry OBO Bot chat in the browser window...")
            save_shot(page, "02-upload-manual-fallback")

        result = send_chat_and_wait_reply(page, args.prompt, timeout_sec=90)
        log(f"E2E Result: {result}")
        time.sleep(args.keep_open)
        browser.close()


if __name__ == "__main__":
    main()
