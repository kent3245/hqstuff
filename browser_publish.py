"""Create split quizzes by working the HelloQuiz website in a real browser window."""

from contextlib import contextmanager
from pathlib import Path
import re
from time import monotonic

SITE = "https://helloquiz.app"
PROFILE = Path(__file__).with_name(".helloquiz-browser")
SIGN_IN_SECONDS = 600
PAGE_MS = 45_000


class BrowserError(ValueError):
    """Something on the website did not go as expected."""


@contextmanager
def open_browser(*, headless=False):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as error:
        raise BrowserError("Install Playwright with python -m pip install -r requirements.txt") from error

    with sync_playwright() as playwright:
        context = None
        problems = []
        # Use a browser that is already installed, with its own separate profile.
        for channel in ("chrome", "msedge"):
            try:
                context = playwright.chromium.launch_persistent_context(
                    str(PROFILE), channel=channel, headless=headless,
                    viewport={"width": 1400, "height": 1000},
                )
                break
            except Error as error:
                problems.append(f"{channel}: {error.message.splitlines()[0]}")
        if context is None:
            raise BrowserError(
                "Could not open Chrome or Edge. If a HelloQuiz window from an earlier run is "
                "still open, close it and try again. " + " | ".join(problems)
            )
        context.set_default_timeout(PAGE_MS)
        try:
            yield context
        except Error as error:
            raise BrowserError(f"Browser problem: {error.message.splitlines()[0]}") from error
        finally:
            try:
                context.close()
            except Error:
                pass


def signed_in_page(context):
    for page in context.pages:
        if page.url.startswith(SITE) and page.get_by_role("button", name="log out").count():
            return page
    return None


def sign_in(context):
    """Return a signed-in page, waiting for the user to sign in when needed."""
    from playwright.sync_api import Error

    page = context.pages[0] if context.pages else context.new_page()
    page.goto(f"{SITE}/account")
    sign_in_link = page.locator('a[href*="/api/account/link"]').first
    page.get_by_role("button", name="log out").or_(sign_in_link).first.wait_for()
    if signed_in_page(context):
        return page

    print("Sign in to HelloQuiz in the browser window that just opened.", flush=True)
    print("Waiting up to 10 minutes. Your password goes only to that window.", flush=True)
    deadline = monotonic() + SIGN_IN_SECONDS
    while monotonic() < deadline:
        if not context.pages:
            raise BrowserError("Login problem: the browser window was closed before you signed in")
        try:
            found = signed_in_page(context)
        except Error:
            found = None  # The page was changing while we looked.
        if found:
            print("Signed in. The login is saved for next time.", flush=True)
            return found
        if context.pages:
            context.pages[0].wait_for_timeout(1000)
    raise BrowserError("Login problem: timed out waiting for you to sign in to HelloQuiz")


def settle(page):
    """Let the page finish loading so that it does not discard what we type."""
    from playwright.sync_api import TimeoutError

    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except TimeoutError:
        pass


def create_quiz(page, source_id, title):
    from playwright.sync_api import TimeoutError

    page.goto(f"{SITE}/quiz/new?remix={source_id}")
    main = page.locator("main")
    main.get_by_text("this quiz will be a remix of").wait_for()
    settle(page)
    box = main.locator('input[type="text"]')
    box.fill(title)
    page.wait_for_timeout(300)
    if box.input_value() != title:
        box.fill(title)
    main.get_by_role("button", name="submit", exact=True).click()
    pattern = re.compile(re.escape(SITE) + r"/quiz/([A-Za-z0-9_-]+)/edit")
    try:
        page.wait_for_url(pattern)
    except TimeoutError as error:
        raise BrowserError(
            f"HelloQuiz did not confirm creating {title!r}. Look for it at {SITE}/dashboard, "
            "and delete it there if it exists, before running this again"
        ) from error
    return pattern.match(page.url)[1]


def configure_quiz(page, new_id, title, filter_on, filter_value):
    """Unlist a quiz and limit it to its regions. Safe to repeat."""
    page.goto(f"{SITE}/quiz/{new_id}/edit")
    main = page.locator("main")
    if title not in main.locator("h1").inner_text():
        raise BrowserError(f"Expected to be editing {title!r}; stopped without changing anything")
    settle(page)

    tabs = main.locator(".tabs")
    tabs.get_by_text("settings", exact=True).click()
    row = main.locator("tr", has_text="show quiz on search pages?")
    row.locator('input[type="checkbox"]').uncheck()
    main.locator("table").get_by_role("button", name="submit", exact=True).click()
    main.get_by_text("settings saved!").wait_for()

    tabs.get_by_text("questions", exact=True).click()
    filters = main.locator("div", has=page.locator(":scope > b", has_text="filter questions")).last
    boxes = filters.locator('input[type="text"]')
    boxes.nth(0).wait_for()

    def saved(response):
        return response.request.method == "PATCH" and response.url.endswith(f"/api/quiz/{new_id}")

    # Clear shapes the original quiz picked by hand, so that only the filter counts.
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response(saved):
        main.get_by_role("button", name="deselect all", exact=True).click()

    boxes.nth(0).fill(filter_on)
    boxes.nth(1).fill(filter_value)
    filters.locator("#opt-filterType-StartsWith").check()
    filters.locator("#opt-filterType-Array").check()
    if boxes.nth(0).input_value() != filter_on or boxes.nth(1).input_value() != filter_value:
        raise BrowserError(f"The filter boxes for {title!r} did not keep what was typed")
    with page.expect_response(saved):
        main.get_by_role("button", name="submit filter & inclusion changes").click()
