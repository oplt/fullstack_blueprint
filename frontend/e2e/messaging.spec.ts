import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Browser } from "@playwright/test";

const email = process.env.E2E_TEST_EMAIL;
const password = process.env.E2E_TEST_PASSWORD;
const adminEmail = process.env.E2E_ADMIN_EMAIL;
const adminPassword = process.env.E2E_ADMIN_PASSWORD;
const apiBaseUrl = process.env.E2E_API_URL ?? "http://localhost:8000";
const viewports = [
    { width: 360, height: 800 },
    { width: 768, height: 900 },
    { width: 1440, height: 1000 },
] as const;

async function authenticatedPage(browser: Browser, username: string, secret: string) {
    const context = await browser.newContext();
    const response = await context.request.post(`${apiBaseUrl}/api/v1/auth/sign-in`, {
        data: { email: username, password: secret },
    });
    expect(response.ok()).toBeTruthy();
    return { context, page: await context.newPage() };
}

test.describe("messaging integration responsive and accessible states", () => {
    test.skip(!email || !password, "Set E2E_TEST_EMAIL and E2E_TEST_PASSWORD");

    test("Messaging tab stays accessible and contained at supported widths and themes", async ({ browser }) => {
        const { context, page } = await authenticatedPage(browser, email ?? "", password ?? "");
        for (const theme of ["light", "dark"] as const) {
            for (const viewport of viewports) {
                await page.setViewportSize(viewport);
                await page.goto("/integrations");
                await page.evaluate((value) => {
                    localStorage.setItem("fullstack-blueprint.theme", JSON.stringify({ colorMode: value }));
                }, theme);
                await page.reload();
                const tab = page.getByRole("tab", { name: "Messaging" });
                await expect(tab).toBeVisible();
                await tab.focus();
                await page.keyboard.press("Enter");
                await expect(page.getByRole("main")).toBeVisible();
                await expect
                    .poll(() =>
                        page.evaluate(
                            () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
                        ),
                    )
                    .toBe(true);
                const accessibility = await new AxeBuilder({ page }).analyze();
                expect(accessibility.violations).toEqual([]);
            }
        }
        await context.close();
    });
});

test.describe("messaging admin dialog keyboard behavior", () => {
    test.skip(!adminEmail || !adminPassword, "Set E2E_ADMIN_EMAIL and E2E_ADMIN_PASSWORD");

    test("Configure dialog opens and restores focus on Escape", async ({ browser }) => {
        const { context, page } = await authenticatedPage(browser, adminEmail ?? "", adminPassword ?? "");
        await page.goto("/admin/integrations");
        const messagingTab = page.getByRole("tab", { name: "Messaging" });
        await messagingTab.focus();
        await page.keyboard.press("Enter");
        const configure = page.getByRole("button", { name: "Configure Telegram" });
        test.skip(!(await configure.count()), "Messaging is disabled or unavailable in this deployment");
        await configure.focus();
        await page.keyboard.press("Enter");
        await expect(page.getByRole("dialog", { name: "Configure Telegram" })).toBeVisible();
        await page.keyboard.press("Escape");
        await expect(page.getByRole("dialog", { name: "Configure Telegram" })).toBeHidden();
        await expect(configure).toBeFocused();
        await context.close();
    });
});
