/** Static Tailwind class maps for shared responsive layout primitives. */

export const cardGridClass = {
    2: "grid-cols-1 @min-[640px]/page-content:grid-cols-2",
    3: "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3",
    4: "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3 @min-[1200px]/page-content:grid-cols-4",
} as const;

export const formGridClass = {
    "1": "grid-cols-1",
    "2": "grid-cols-1 @min-[640px]/page-content:grid-cols-2",
    "3": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3",
    "4": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3 @min-[1200px]/page-content:grid-cols-4",
    "6-6": "grid-cols-1 @min-[640px]/page-content:grid-cols-2",
    "4-4-4": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:grid-cols-3",
    "8-4": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:[grid-template-columns:minmax(0,2fr)_minmax(0,1fr)]",
    "4-8": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:[grid-template-columns:minmax(0,1fr)_minmax(0,2fr)]",
    "3-9": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:[grid-template-columns:minmax(0,1fr)_minmax(0,3fr)]",
    "9-3": "grid-cols-1 @min-[640px]/page-content:grid-cols-2 @min-[960px]/page-content:[grid-template-columns:minmax(0,3fr)_minmax(0,1fr)]",
} as const;

export const splitRatioClass = {
    "8-4": {
        md: "@min-[640px]/page-content:[grid-template-columns:minmax(0,2fr)_minmax(280px,1fr)]",
        lg: "@min-[960px]/page-content:[grid-template-columns:minmax(0,2fr)_minmax(280px,1fr)]",
        xl: "@min-[1200px]/page-content:[grid-template-columns:minmax(0,2fr)_minmax(280px,1fr)]",
    },
    "9-3": {
        md: "@min-[640px]/page-content:[grid-template-columns:minmax(0,3fr)_minmax(240px,1fr)]",
        lg: "@min-[960px]/page-content:[grid-template-columns:minmax(0,3fr)_minmax(240px,1fr)]",
        xl: "@min-[1200px]/page-content:[grid-template-columns:minmax(0,3fr)_minmax(240px,1fr)]",
    },
    "3-9": {
        md: "@min-[640px]/page-content:[grid-template-columns:minmax(220px,1fr)_minmax(0,3fr)]",
        lg: "@min-[960px]/page-content:[grid-template-columns:minmax(220px,1fr)_minmax(0,3fr)]",
        xl: "@min-[1200px]/page-content:[grid-template-columns:minmax(220px,1fr)_minmax(0,3fr)]",
    },
    "4-8": {
        md: "@min-[640px]/page-content:[grid-template-columns:minmax(280px,1fr)_minmax(0,2fr)]",
        lg: "@min-[960px]/page-content:[grid-template-columns:minmax(280px,1fr)_minmax(0,2fr)]",
        xl: "@min-[1200px]/page-content:[grid-template-columns:minmax(280px,1fr)_minmax(0,2fr)]",
    },
} as const;

export type ResponsiveCardColumns = keyof typeof cardGridClass;
export type FormGridColumns = keyof typeof formGridClass;
export type WorkspaceSplitRatio = keyof typeof splitRatioClass;
export type WorkspaceSplitSideFrom = keyof (typeof splitRatioClass)["8-4"];
