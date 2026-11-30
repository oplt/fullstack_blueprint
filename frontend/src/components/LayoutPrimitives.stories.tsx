import type { Meta, StoryObj } from "@storybook/react-vite";
import { FolderOpen, Save, Search, ListChecks, Users } from "lucide-react";
import { ActionBar, Inline, PageHeader, PageShell, PageToolbar, Stack } from "./PageLayout";
import { Button } from "./ui/button";
import { FormField } from "./ui/form-field";
import { FormGrid } from "./ui/FormGrid";
import { WorkspaceSplit } from "./ui/WorkspaceSplit";
import { SectionCard } from "./Section";
import { StatCard } from "./Metrics";
import { ResponsiveCardGrid } from "./Section";

const meta = {
    title: "Blueprint/Layout primitives",
    parameters: { layout: "fullscreen" },
} satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

export const Gallery: Story = {
    render: () => (
        <main className="px-3 py-3 sm:px-6 sm:py-4">
            <PageShell>
                <PageHeader
                    title="Layout primitives"
                    description="Compose pages from shared structure instead of feature-specific wrappers."
                    icon={<FolderOpen aria-hidden="true" />}
                    primaryAction={<Button type="button">Primary</Button>}
                    secondaryActions={
                        <Button type="button" variant="outline">
                            Secondary
                        </Button>
                    }
                />
                <PageToolbar aria-label="Example toolbar">
                    <Inline gap="xs">
                        <Button type="button" variant="outline">
                            <Search aria-hidden="true" /> Search
                        </Button>
                        <Button type="button" variant="ghost">
                            Filter
                        </Button>
                    </Inline>
                </PageToolbar>
                <Stack gap="md">
                    <ResponsiveCardGrid columns={3}>
                        <StatCard label="Projects" value={12} icon={<FolderOpen aria-hidden="true" />} />
                        <StatCard label="Members" value={8} color="secondary" icon={<Users aria-hidden="true" />} />
                        <StatCard label="Tasks" value={42} color="success" icon={<ListChecks aria-hidden="true" />} />
                    </ResponsiveCardGrid>
                    <SectionCard title="Form composition" description="Responsive form grid and action bar.">
                        <FormGrid columns="4-4-4">
                            <FormField label="Name" placeholder="Project name" />
                            <FormField label="Owner" placeholder="Owner" />
                            <FormField as="select" label="Visibility">
                                <option>Workspace</option>
                                <option>Private</option>
                            </FormField>
                        </FormGrid>
                        <ActionBar className="mt-4">
                            <Button type="button" variant="ghost">
                                Cancel
                            </Button>
                            <Button type="button">
                                <Save aria-hidden="true" /> Save
                            </Button>
                        </ActionBar>
                    </SectionCard>
                    <WorkspaceSplit
                        ratio="8-4"
                        main={
                            <SectionCard title="Main content" description="Primary workspace content.">
                                <Stack gap="xs">
                                    <p>Long content stays readable and scrolls inside its own region when needed.</p>
                                </Stack>
                            </SectionCard>
                        }
                        side={
                            <SectionCard title="Secondary" description="Metadata or context.">
                                <p>Secondary panel collapses on narrow containers.</p>
                            </SectionCard>
                        }
                    />
                </Stack>
            </PageShell>
        </main>
    ),
};
