import type { Meta, StoryObj } from "@storybook/react-vite";

const meta = {
    title: "Blueprint/Design system/Typography",
    tags: ["autodocs"],
    parameters: { layout: "padded" },
} satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

export const Scale: Story = {
    render: () => (
        <div className="grid max-w-3xl gap-6">
            <h1 className="text-5xl/none tracking-[-2.4px] font-semibold font-semibold">Marketing hero</h1>
            <h2 className="text-[2rem]/10 tracking-[-1.28px] font-semibold font-semibold">Major section</h2>
            <h3 className="text-xl/7 tracking-[-0.4px] font-semibold font-semibold">Sub-section and card title</h3>
            <p className="text-2xl/8 tracking-[-0.48px] font-semibold font-semibold">Application page title</p>
            <p className="text-sm/5 tracking-[-0.28px] font-medium font-medium">Strong navigation label</p>
            <p className="font-mono text-xs/4 font-medium font-medium uppercase">Technical section eyebrow</p>
            <p className="text-base/6">Lead paragraph uses the large body role.</p>
            <p className="text-sm/5">Default body uses the shared text face and tokenized color.</p>
            <p className="text-xs/4 text-muted-foreground">Caption text remains readable at compact sizes.</p>
            <pre className="rounded-md border border-border bg-card p-4 font-mono text-sm/5">const answer = 42;</pre>
        </div>
    ),
};
export const LongContent: Story = {
    render: () => (
        <p className="max-w-prose">
            Blueprint typography is designed for sustained reading. This fixture intentionally contains a longer
            paragraph so wrapping, line height, contrast, and dark-mode surfaces can be reviewed at desktop and mobile
            widths without a backend or generated content.
        </p>
    ),
};
export const AccessibleHeading: Story = {
    render: () => (
        <section aria-labelledby="typography-story-heading" className="grid gap-2">
            <h2 id="typography-story-heading">Accessible section heading</h2>
            <p>Semantic heading levels are explicit instead of relying on visual styling alone.</p>
        </section>
    ),
};
