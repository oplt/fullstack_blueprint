import type { Meta, StoryObj } from "@storybook/react-vite";
import { AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogTitle } from "./ui/alert-dialog";
import { Button } from "./ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "./ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "./ui/dialog";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";
import { ResponsiveDrawer } from "./ui/responsive-drawer";
import { Sheet, SheetContent } from "./ui/sheet";
import { Switch } from "./ui/switch";
import { Tabs, TabsList, TabsPanel, TabsTrigger } from "./ui/tabs";
import { FormGrid } from "./ui/FormGrid";
import { WorkspaceSplit } from "./ui/WorkspaceSplit";
import { ResponsiveCardGrid } from "./Section";
import { StatCard } from "./Metrics";
import { Calendar } from "./ui/calendar";
import { LineChartCard } from "./ui/charts";
import { StatusDot } from "./ui/StatusDot";
import { PageShell } from "./PageLayout";
import { Plus } from "lucide-react";

const splitRatios = ["8-4", "9-3", "3-9", "4-8"] as const;
const splitSideFrom = ["md", "lg", "xl"] as const;
const chartData = [
    { month: "Jan", count: 3 },
    { month: "Feb", count: 5 },
];
const chartSeries = [{ dataKey: "count", label: "Count" }];

const meta = {
    title: "Blueprint/Design contracts",
    parameters: { layout: "fullscreen" },
} satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

export const Gallery: Story = {
    render: () => (
        <div className="grid gap-6 p-4">
            <div data-testid="container-card-4" className="@container/page-content w-full">
                <ResponsiveCardGrid columns={4}>
                    <div>1</div>
                    <div>2</div>
                    <div>3</div>
                    <div>4</div>
                </ResponsiveCardGrid>
            </div>
            <div data-testid="container-form-8-4" className="@container/page-content w-full">
                <FormGrid columns="8-4">
                    <div>main</div>
                    <div>side</div>
                </FormGrid>
            </div>
            <div data-testid="container-split-8-4" className="@container/page-content w-full">
                <WorkspaceSplit ratio="8-4" sideFrom="lg" main={<div>main</div>} side={<div>side</div>} />
            </div>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                <Card data-testid="card-default">
                    <CardHeader data-testid="card-header-default">
                        <CardTitle>Default</CardTitle>
                    </CardHeader>
                    <CardContent data-testid="card-content-default">Content</CardContent>
                    <CardFooter data-testid="card-footer-default">Footer</CardFooter>
                </Card>
                <Card data-testid="card-sm" size="sm">
                    <CardContent data-testid="card-content-sm">Compact</CardContent>
                </Card>
                <Card data-testid="card-lg" size="lg">
                    <CardContent data-testid="card-content-lg">Large</CardContent>
                </Card>
                <Card data-testid="card-subtle" variant="subtle">
                    <CardContent>Subtle</CardContent>
                </Card>
                <Card data-testid="card-outlined" variant="outlined">
                    <CardContent>Outlined</CardContent>
                </Card>
                <Card data-testid="card-flat" variant="flat">
                    <CardContent>Flat</CardContent>
                </Card>
            </div>
            <div className="flex flex-wrap items-center gap-4">
                <Switch data-testid="switch-default" />
                <Switch data-testid="switch-sm" size="sm" />
                <Button data-testid="button-category" variant="category">
                    Category
                </Button>
                <Button data-testid="button-invalid" aria-invalid="true">
                    Invalid
                </Button>
                <Button data-testid="button-icon" size="icon-sm">
                    <Plus aria-hidden="true" />
                </Button>
            </div>
            <Tabs defaultValue="one" orientation="vertical" className="w-80">
                <TabsList>
                    <TabsTrigger value="one">One</TabsTrigger>
                    <TabsTrigger value="two">Two</TabsTrigger>
                </TabsList>
                <TabsPanel value="one">First</TabsPanel>
                <TabsPanel value="two">Second</TabsPanel>
            </Tabs>
            <div className="grid gap-4 sm:grid-cols-3">
                <StatCard data-testid="stat-success" label="Success" value={1} color="success" icon={<span />} />
                <StatCard data-testid="stat-warning" label="Warning" value={2} color="warning" icon={<span />} />
                <StatCard data-testid="stat-error" label="Error" value={3} color="error" icon={<span />} />
            </div>
            <Popover open>
                <PopoverTrigger>Open</PopoverTrigger>
                <PopoverContent data-testid="popover-default">Popover</PopoverContent>
            </Popover>
            <Dialog open onOpenChange={() => undefined}>
                <DialogContent data-testid="dialog-default" className="max-w-md">
                    <DialogHeader data-testid="dialog-header">
                        <DialogTitle>Dialog</DialogTitle>
                        <DialogDescription>Description</DialogDescription>
                    </DialogHeader>
                    <div className="h-96">Tall content</div>
                    <DialogFooter data-testid="dialog-footer">
                        <Button type="button">Save</Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
            <AlertDialog open onOpenChange={() => undefined}>
                <AlertDialogContent data-testid="alert-dialog-default">
                    <AlertDialogTitle>Alert</AlertDialogTitle>
                    <AlertDialogDescription>Description</AlertDialogDescription>
                </AlertDialogContent>
            </AlertDialog>
            <Sheet open onOpenChange={() => undefined}>
                <SheetContent side="left" title="Sheet" description="Description">
                    <div data-testid="sheet-content">Sheet body</div>
                </SheetContent>
            </Sheet>
            <ResponsiveDrawer open onOpenChange={() => undefined} side="right" title="Drawer">
                <div data-testid="drawer-content">Drawer body</div>
            </ResponsiveDrawer>
            <div data-testid="calendar-wrap">
                <Calendar mode="single" />
            </div>
            <div data-testid="chart-wrap">
                <LineChartCard
                    title="Chart contract"
                    description="Chart rendering"
                    data={chartData}
                    xKey="month"
                    series={chartSeries}
                    height={240}
                />
            </div>
        </div>
    ),
};

export const Extended: Story = {
    render: () => (
        <div className="grid gap-6 p-4">
            {splitRatios.flatMap((ratio) =>
                splitSideFrom.map((sideFrom) => (
                    <div
                        key={`${ratio}-${sideFrom}`}
                        data-testid={`container-split-${ratio}-${sideFrom}`}
                        className="@container/page-content w-full"
                    >
                        <WorkspaceSplit
                            ratio={ratio}
                            sideFrom={sideFrom}
                            main={<div>main</div>}
                            side={<div>side</div>}
                        />
                    </div>
                )),
            )}
            <div data-testid="density-default">
                <PageShell>
                    <div>Default density</div>
                </PageShell>
            </div>
            <div data-testid="density-dense">
                <PageShell dense>
                    <div>Dense density</div>
                </PageShell>
            </div>
            <div className="flex flex-wrap items-center gap-4">
                <Button data-testid="button-size-xs" size="xs">
                    <Plus aria-hidden="true" /> Extra small
                </Button>
                <Button data-testid="button-size-sm" size="sm">
                    <Plus aria-hidden="true" /> Small
                </Button>
                <Button data-testid="button-size-default" size="default">
                    <Plus aria-hidden="true" /> Default
                </Button>
                <Button data-testid="button-size-lg" size="lg">
                    <Plus aria-hidden="true" /> Large
                </Button>
            </div>
            <div className="flex flex-wrap items-center gap-4">
                <StatusDot data-testid="status-dot-neutral" tone="neutral" />
                <StatusDot data-testid="status-dot-success" tone="success" />
                <StatusDot data-testid="status-dot-warning" tone="warning" />
                <StatusDot data-testid="status-dot-danger" tone="danger" />
                <StatusDot data-testid="status-dot-recording" tone="recording" />
                <StatusDot data-testid="status-dot-generating" tone="generating" />
            </div>
            <div data-testid="chart-default-height-wrap">
                <LineChartCard
                    title="Chart default height"
                    description="Chart rendering"
                    data={chartData}
                    xKey="month"
                    series={chartSeries}
                />
            </div>
            <Popover open>
                <PopoverTrigger>Open wide</PopoverTrigger>
                <PopoverContent data-testid="popover-wide" className="w-[40rem]">
                    Wide popover
                </PopoverContent>
            </Popover>
        </div>
    ),
};
