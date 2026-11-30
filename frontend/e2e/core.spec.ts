import { randomUUID } from "node:crypto";
import { expect, test } from "@playwright/test";

test("registers, signs in, manages a workspace and signs out", async ({ page, context }) => {
    const email = `blueprint-${randomUUID()}@example.com`;
    const password = "Blueprint-test-password-28!";
    const apiBaseUrl = process.env.E2E_API_URL ?? "http://localhost:8000";
    // Authenticated writes are cookie-based, so the API also requires the
    // request Origin to match an allowed frontend origin (CSRF defense in depth).
    const frontendOrigin = process.env.E2E_BASE_URL ?? "http://localhost:5173";
    const unexpectedErrors: string[] = [];
    page.on("pageerror", (error) => unexpectedErrors.push(error.message));
    page.on("response", (response) => {
        if (response.status() >= 500) unexpectedErrors.push(response.url());
    });

    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/$/);
    await page.getByRole("button", { name: "Create account", exact: true }).click();
    const form = page.locator("form").first();
    await form.getByLabel("Full name").fill("Blueprint Test");
    await form.getByLabel("Email", { exact: true }).fill(email);
    await form.getByLabel("Password", { exact: true }).fill(password);
    await form.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByText(/you can sign in shortly/i)).toBeVisible();

    await form.getByLabel("Email", { exact: true }).fill(email);
    await form.getByLabel("Password", { exact: true }).fill(password);
    await form.getByRole("button", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/dashboard$/);
    await expect(page.getByRole("main")).toBeVisible();
    await expect(page.getByRole("link", { name: "Skip to main content" })).toBeAttached();

    const csrfCookieName = process.env.E2E_CSRF_COOKIE ?? "blueprint_csrf";
    // Read every cookie instead of filtering by one URL host. The browser and
    // API may legitimately use either localhost or 127.0.0.1, and host-only
    // cookies are then invisible to a URL-filtered lookup for the other host.
    const cookies = await context.cookies();
    const csrfCookie = cookies.find(({ name }) => name === csrfCookieName);
    expect(csrfCookie).toBeDefined();
    expect(csrfCookie?.path).toBe("/");
    const csrfHeaders = { "X-CSRF-Token": csrfCookie?.value ?? "", Origin: frontendOrigin };
    const organizationSlug = `workspace-${randomUUID()}`;
    const organization = await context.request.post(`${apiBaseUrl}/api/v1/organizations`, {
        data: { name: "Template workspace", slug: organizationSlug },
        headers: csrfHeaders,
    });
    expect(organization).toBeOK();
    await expect(organization.json()).resolves.toMatchObject({ slug: organizationSlug });

    const subscription = await context.request.put(`${apiBaseUrl}/api/v1/platform/billing/subscription`, {
        data: { plan_code: "free" },
        headers: csrfHeaders,
    });
    expect(subscription).toBeOK();
    await expect(subscription.json()).resolves.toMatchObject({ plan: { code: "free" } });

    const entitlement = await context.request.get(`${apiBaseUrl}/api/v1/platform/entitlements/core_access`);
    expect(entitlement).toBeOK();
    await expect(entitlement.json()).resolves.toEqual({ key: "core_access", enabled: true });

    await page.getByRole("button", { name: "Language" }).click();
    await page.getByRole("button", { name: "Français" }).click();
    await expect.poll(() => page.evaluate(() => document.documentElement.lang)).toBe("fr");
    await page.getByRole("button", { name: "Langue" }).click();
    await page.getByRole("button", { name: "English" }).click();
    await page.getByRole("button", { name: /^Theme:/ }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("button", { name: "Open navigation menu" }).click();
    await page.getByRole("link", { name: "Projects", exact: true }).click();
    await expect(page).toHaveURL(/\/projects$/);
    await page.getByRole("button", { name: "New project" }).first().click();
    await page.getByLabel("Project name").fill("Blueprint example");
    await page.getByRole("button", { name: "Create Project", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Blueprint example" })).toBeVisible();

    await context.clearCookies({ name: process.env.E2E_ACCESS_COOKIE ?? "blueprint_access" });
    const refreshed = page.waitForResponse((response) => response.url().endsWith("/auth/refresh") && response.ok());
    await page.reload();
    await refreshed;
    await expect(page.getByRole("heading", { name: "Blueprint example" })).toBeVisible();

    await page.goto("/profile");
    await expect(page.getByRole("heading", { name: "Profile", exact: true })).toBeVisible();
    await page.goto("/ai");
    await expect(page.getByRole("heading", { name: "Feature unavailable" })).toBeVisible();
    await page.goto("/admin/users");
    await expect(page).toHaveURL(/\/dashboard$/);

    await page.getByRole("button", { name: "Open navigation menu" }).click();
    await page.getByRole("button", { name: "Open account menu" }).click();
    const logoutFinished = page.waitForResponse((response) => response.url().endsWith("/auth/logout") && response.ok());
    await page.getByRole("menuitem", { name: "Sign out" }).click();
    await logoutFinished;
    await expect(page).toHaveURL(/\/$/);
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/$/);
    expect(unexpectedErrors).toEqual([]);
});
