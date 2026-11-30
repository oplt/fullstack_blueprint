/**
 * Shared static overlay recipes. These are plain class strings, not a styling
 * framework: each surface still owns its geometry, surface and sizing.
 */

export const overlayBackdropClass =
    "fixed inset-0 isolate z-(--z-portal-stack) bg-overlay-background transition-opacity duration-(--motion-normal) ease-ui data-[starting-style]:opacity-0 data-[ending-style]:opacity-0 supports-backdrop-filter:backdrop-blur-xs";

export const floatingPopupTransitionClass =
    "origin-(--transform-origin) text-sm/5 outline-hidden transition-[opacity,scale] duration-(--motion-fast) ease-ui data-[starting-style]:scale-95 data-[starting-style]:opacity-0 data-[ending-style]:scale-95 data-[ending-style]:opacity-0";

export const modalPopupTransitionClass =
    "transition-[opacity,scale] duration-(--motion-normal) ease-ui data-[starting-style]:scale-95 data-[starting-style]:opacity-0 data-[ending-style]:scale-95 data-[ending-style]:opacity-0";

export const directionalDrawerClass =
    "fixed inset-y-0 z-(--z-portal-stack) flex flex-col border-border bg-card shadow-overlay outline-none transition-transform duration-(--motion-slow) ease-ui";

export const directionalDrawerSideClass = {
    left: "left-0 border-r data-[starting-style]:-translate-x-full data-[ending-style]:-translate-x-full",
    right: "right-0 border-l data-[starting-style]:translate-x-full data-[ending-style]:translate-x-full",
} as const;
