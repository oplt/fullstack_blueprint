import { expect, test, type Page } from "@playwright/test";

const story = "blueprint-design-contracts--gallery";

async function openStory(page: Page, viewport = { width: 1280, height: 900 }) {
    await page.setViewportSize(viewport);
    await page.goto(`/iframe.html?id=${story}&viewMode=story&globals=theme:light`);
    await page.locator("#storybook-root").waitFor();
    await page.evaluate(() => document.fonts.ready);
}

async function setContainerWidth(page: Page, testId: string, width: number) {
    await page.locator(`[data-testid="${testId}"]`).evaluate((element, value) => {
        (element as HTMLElement).style.width = `${value}px`;
    }, width);
    await page.waitForTimeout(150);
}

async function gridColumnCount(page: Page, testId: string) {
    return page
        .locator(`[data-testid="${testId}"] > *`)
        .first()
        .evaluate((element) => getComputedStyle(element).gridTemplateColumns.split(/\s+/).length);
}

test("responsive grids switch at content widths 640, 960 and 1200", async ({ page }) => {
    await openStory(page);
    for (const [width, expected] of [
        [639, 1],
        [640, 2],
        [959, 2],
        [960, 3],
        [1199, 3],
        [1200, 4],
    ] as const) {
        await setContainerWidth(page, "container-card-4", width);
        await expect
            .poll(() => gridColumnCount(page, "container-card-4"), `card-4 at ${width}px`)
            .toBe(expected);
    }
    for (const [width, expected] of [
        [639, 1],
        [640, 2],
        [960, 2],
    ] as const) {
        await setContainerWidth(page, "container-form-8-4", width);
        await expect
            .poll(() => gridColumnCount(page, "container-form-8-4"), `form-8-4 at ${width}px`)
            .toBe(expected);
    }
    await setContainerWidth(page, "container-split-8-4", 959);
    await expect.poll(() => gridColumnCount(page, "container-split-8-4")).toBe(1);
    await setContainerWidth(page, "container-split-8-4", 960);
    await expect.poll(() => gridColumnCount(page, "container-split-8-4")).toBe(2);
    const tracks = await page
        .locator('[data-testid="container-split-8-4"] > *')
        .first()
        .evaluate((element) => getComputedStyle(element).gridTemplateColumns.split(/\s+/).map(parseFloat));
    expect(tracks[0]).toBeGreaterThan(tracks[1]);
});

test("card densities and surfaces share component-local padding", async ({ page }) => {
    await openStory(page);
    const padding = (testId: string) =>
        page.locator(`[data-testid="${testId}"]`).evaluate((element) => getComputedStyle(element).paddingTop);
    expect(await padding("card-default")).toBe("12px");
    expect(await padding("card-sm")).toBe("8px");
    expect(await padding("card-lg")).toBe("16px");
    expect(await padding("card-flat")).toBe("0px");
    const contentPadding = (testId: string) =>
        page.locator(`[data-testid="${testId}"]`).evaluate((element) => getComputedStyle(element).paddingLeft);
    expect(await contentPadding("card-content-default")).toBe("12px");
    expect(await contentPadding("card-content-sm")).toBe("8px");
    expect(await contentPadding("card-content-lg")).toBe("16px");
    expect(
        await page
            .locator('[data-testid="card-content-default"]')
            .evaluate((element) => getComputedStyle(element.parentElement as HTMLElement).paddingTop),
    ).toBe("12px");
    const background = (testId: string) =>
        page.locator(`[data-testid="${testId}"]`).evaluate((element) => getComputedStyle(element).backgroundColor);
    expect(await background("card-subtle")).not.toBe(await background("card-default"));
    expect(await background("card-outlined")).toBe("rgba(0, 0, 0, 0)");
    const border = (testId: string) =>
        page.locator(`[data-testid="${testId}"]`).evaluate((element) => getComputedStyle(element).borderTopWidth);
    expect(await border("card-flat")).toBe("0px");
});

test("overlays preserve viewport constraints, widths and transitions", async ({ page }) => {
    await openStory(page);
    const viewport = page.viewportSize()!;
    const dialog = page.locator('[data-testid="dialog-default"]');
    await expect(dialog).toBeVisible();
    const dialogStyles = await dialog.evaluate((element) => {
        const style = getComputedStyle(element);
        return {
            maxHeight: parseFloat(style.maxHeight),
            maxWidth: parseFloat(style.maxWidth),
            transition: style.transitionProperty,
        };
    });
    expect(dialogStyles.maxHeight).toBeLessThanOrEqual(viewport.height - 32);
    expect(dialogStyles.maxWidth).toBeLessThanOrEqual(viewport.width - 32);
    expect(dialogStyles.transition).toContain("opacity");
    expect(dialogStyles.transition).toContain("scale");
    expect(
        await page.locator('[data-testid="dialog-header"]').evaluate((element) => getComputedStyle(element).paddingRight),
    ).toBe("44px");
    const footer = await page.locator('[data-testid="dialog-footer"]').evaluate((element) => {
        const style = getComputedStyle(element);
        return {
            marginLeft: style.marginLeft,
            marginBottom: style.marginBottom,
            padding: style.padding,
            radius: style.borderBottomLeftRadius,
        };
    });
    expect(footer.marginLeft).toBe("-24px");
    expect(footer.marginBottom).toBe("-24px");
    expect(footer.padding).toBe("24px");
    expect(footer.radius).toBe("16px");
    await expect(page.locator('[data-testid="alert-dialog-default"]')).toBeVisible();
    await expect(page.locator('[data-testid="popover-default"]')).toHaveCSS("width", "288px");
    await expect(page.locator('[data-testid="popover-default"]')).toHaveCSS("padding", "12px");
    await expect(page.locator('[data-testid="drawer-content"]')).toBeVisible();
    const drawer = page.locator('[data-side="right"]').last();
    await expect(drawer).toHaveCSS("width", "448px");
});

test("mobile sheet and drawer anchoring", async ({ page }) => {
    await openStory(page, { width: 375, height: 800 });
    const sheet = page.locator('[data-side="left"]');
    await expect(sheet).toHaveCSS("width", "288px");
    await expect(sheet).toHaveCSS("border-right-width", "1px");
    const sheetBox = await sheet.boundingBox();
    expect(sheetBox?.x).toBe(0);
    const drawer = page.locator('[data-side="right"]').last();
    await expect(drawer).toHaveCSS("width", "375px");
    await expect(drawer).toHaveCSS("border-left-width", "1px");
    await page.setViewportSize({ width: 1280, height: 900 });
    await expect(sheet).toBeHidden();
});

test("compact controls and vertical tabs match the design contract", async ({ page }) => {
    await openStory(page);
    await expect(page.locator('[data-testid="switch-default"]')).toHaveCSS("width", "36px");
    await expect(page.locator('[data-testid="switch-default"]')).toHaveCSS("height", "20px");
    await expect(page.locator('[data-testid="switch-sm"]')).toHaveCSS("width", "28px");
    await expect(page.locator('[data-testid="switch-sm"]')).toHaveCSS("height", "16px");
    await expect(page.locator('[data-testid="switch-sm"] > *')).toHaveCSS("width", "12px");
    await expect(page.locator('[data-slot="tabs"]')).toHaveCSS("flex-direction", "row");
    await expect(page.locator('[data-slot="tabs-list"]')).toHaveCSS("flex-direction", "column");
    await expect(page.locator('[data-testid="button-category"]')).toHaveCSS("border-radius", "64px");
    await expect(page.locator('[data-testid="button-invalid"]')).toHaveCSS("border-top-color", "rgb(238, 0, 0)");
    await expect(page.locator('[data-testid="button-icon"] svg')).toHaveCSS("width", "14px");
});

test("stat icons use semantic tone surfaces", async ({ page }) => {
    await openStory(page);
    const tones = await page.locator('[data-tone]').evaluateAll((elements) =>
        elements.map((element) => {
            const style = getComputedStyle(element);
            return `${style.backgroundColor}|${style.color}`;
        }),
    );
    expect(new Set(tones.slice(0, 3)).size).toBe(3);
});

test("calendar and chart integrations render with retained hooks", async ({ page }) => {
    await openStory(page);
    await expect(page.locator('[data-testid="calendar-wrap"] .ui-calendar')).toBeVisible();
    const daySize = await page
        .locator('[data-testid="calendar-wrap"] [data-day]')
        .first()
        .evaluate((element) => getComputedStyle(element).height);
    expect(parseFloat(daySize)).toBeGreaterThanOrEqual(28);
    await expect(page.locator('[data-testid="chart-wrap"] .ui-chart-plot')).toBeVisible();
    await expect(page.locator('[data-testid="chart-wrap"] .recharts-surface').first()).toBeVisible();
});
