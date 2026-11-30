import {
    flexRender,
    getCoreRowModel,
    getExpandedRowModel,
    getFilteredRowModel,
    getPaginationRowModel,
    getSortedRowModel,
    useReactTable,
    type ColumnDef,
    type ExpandedState,
    type Header,
    type OnChangeFn,
    type PaginationState,
    type RowSelectionState,
    type SortingState,
    type Table as TanStackTable,
    type VisibilityState,
} from "@tanstack/react-table";
import {
    ArrowDown,
    ArrowUp,
    ChevronDown,
    ChevronRight,
    Download,
    Search,
    SlidersHorizontal,
    Inbox,
} from "lucide-react";
import { Fragment, useState, type ReactNode } from "react";
import { Popover, PopoverContent, PopoverTrigger } from "./popover";
import { Button } from "./button";
import { EmptyState } from "../Feedback";
import { Input } from "./input";
import { Checkbox } from "./checkbox";
import { NativeSelect } from "./native-select";
import { Skeleton } from "./skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "./table";
import { cn } from "@/lib/utils";

export type AdvancedDataTableProps<T> = {
    columns: ColumnDef<T, any>[];
    data: T[];
    getRowId?: (row: T, index: number, parent?: { id: string }) => string;
    ariaLabel: string;
    loading?: boolean;
    error?: ReactNode;
    emptyTitle?: string;
    emptyDescription?: string;
    emptyAction?: ReactNode;
    emptyIcon?: ReactNode;
    globalFilter?: string;
    onGlobalFilterChange?: (value: string) => void;
    searchable?: boolean;
    searchPlaceholder?: string;
    enableRowSelection?: boolean;
    selectedRowIds?: RowSelectionState;
    onSelectedRowIdsChange?: (selection: RowSelectionState) => void;
    enableColumnVisibility?: boolean;
    enableColumnResizing?: boolean;
    enableSorting?: boolean;
    enableExpanding?: boolean;
    renderSubComponent?: (row: T) => ReactNode;
    manualPagination?: boolean;
    manualFiltering?: boolean;
    pageCount?: number;
    totalCount?: number;
    pagination?: PaginationState;
    onPaginationChange?: (pagination: PaginationState) => void;
    pageSizeOptions?: number[];
    density?: "compact" | "comfortable";
    onDensityChange?: (density: "compact" | "comfortable") => void;
    showDensityToggle?: boolean;
    stickyHeader?: boolean;
    stickyFirstColumn?: boolean;
    selectedRowId?: string | null;
    onRowClick?: (row: T) => void;
    csvFileName?: string;
    onExport?: (rows: T[]) => void;
    toolbarStart?: ReactNode;
    toolbarEnd?: ReactNode;
};

function resolveUpdater<T>(updater: T | ((previous: T) => T), previous: T): T {
    return typeof updater === "function" ? (updater as (previous: T) => T)(previous) : updater;
}
function csvValue(value: unknown): string {
    const raw = value == null ? "" : typeof value === "string" ? value : JSON.stringify(value);
    const text = /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw;
    return `"${text.replaceAll('"', '""')}"`;
}
function downloadCsvFromRows(
    columns: { id: string }[],
    rows: { getValue: (id: string) => unknown }[],
    fileName: string,
) {
    const headers = columns.map((column) => csvValue(column.id));
    const body = rows.map((row) => columns.map((column) => csvValue(row.getValue(column.id))).join(","));
    const blob = new Blob([[headers.join(","), ...body].join("\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = fileName.endsWith(".csv") ? fileName : `${fileName}.csv`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
}

function columnResizeKeyHandler(
    columnId: string,
    getSize: () => number,
    minSize: number | undefined,
    setColumnSizing: (updater: (prev: Record<string, number>) => Record<string, number>) => void,
) {
    return (event: React.KeyboardEvent<HTMLButtonElement>) => {
        const delta = event.key === "ArrowLeft" ? -8 : event.key === "ArrowRight" ? 8 : 0;
        if (!delta) return;
        event.preventDefault();
        const next = Math.max(minSize ?? 40, getSize() + delta);
        setColumnSizing((prev) => ({ ...prev, [columnId]: next }));
    };
}

function SortIndicator({ sort }: { sort: false | "asc" | "desc" }) {
    if (sort === "asc") return <ArrowUp aria-hidden="true" />;
    if (sort === "desc") return <ArrowDown aria-hidden="true" />;
    return null;
}

function ColumnResizeHandle<T>({ header, table }: { header: Header<T, unknown>; table: TanStackTable<T> }) {
    return (
        <button
            type="button"
            className="absolute right-0 top-0 h-full w-1 cursor-col-resize touch-none select-none border-0 bg-transparent p-0 hover:bg-primary"
            aria-label={`Resize ${header.column.id} column`}
            onMouseDown={header.getResizeHandler()}
            onTouchStart={header.getResizeHandler()}
            onKeyDown={columnResizeKeyHandler(
                header.column.id,
                () => header.column.getSize(),
                header.column.columnDef.minSize,
                table.setColumnSizing,
            )}
        />
    );
}

function DataTableHeaderCell<T>({
    header,
    table,
    stickyFirstColumn,
    enableColumnResizing,
}: {
    header: Header<T, unknown>;
    table: TanStackTable<T>;
    stickyFirstColumn: boolean;
    enableColumnResizing: boolean;
}) {
    const sort = header.column.getIsSorted();
    const label = flexRender(header.column.columnDef.header, header.getContext());
    return (
        <TableHead
            scope="col"
            colSpan={header.colSpan}
            className={cn(
                "relative text-foreground font-semibold",
                stickyFirstColumn && header.column.getIndex() === 0 && "sticky left-0 z-(--z-sticky) bg-muted",
            )}
            style={{ width: header.getSize() }}
            aria-sort={sort === "asc" ? "ascending" : sort === "desc" ? "descending" : undefined}
        >
            {header.isPlaceholder ? null : header.column.getCanSort() ? (
                <button
                    type="button"
                    className="inline-flex cursor-pointer select-none items-center gap-1 bg-transparent p-0 text-inherit control-focus"
                    onClick={header.column.getToggleSortingHandler()}
                >
                    {label}
                    <SortIndicator sort={sort} />
                </button>
            ) : (
                label
            )}
            {enableColumnResizing && header.column.getCanResize() ? (
                <ColumnResizeHandle header={header} table={table} />
            ) : null}
        </TableHead>
    );
}

function DataTableToolbar<T>({
    table,
    ariaLabel,
    searchable,
    searchPlaceholder,
    globalFilter,
    showDensityToggle,
    density,
    onDensityChange,
    densityProp,
    setInternalDensity,
    enableColumnVisibility,
    csvFileName,
    onExport,
    exportRows,
    toolbarStart,
    toolbarEnd,
}: {
    table: TanStackTable<T>;
    ariaLabel: string;
    searchable: boolean;
    searchPlaceholder: string;
    globalFilter: string;
    showDensityToggle?: boolean;
    density: "compact" | "comfortable";
    onDensityChange?: (density: "compact" | "comfortable") => void;
    densityProp?: "compact" | "comfortable";
    setInternalDensity: (value: "compact" | "comfortable") => void;
    enableColumnVisibility?: boolean;
    csvFileName?: string;
    onExport?: (rows: T[]) => void;
    exportRows: () => void;
    toolbarStart?: ReactNode;
    toolbarEnd?: ReactNode;
}) {
    return (
        <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                {searchable ? (
                    <label className="relative min-w-52 flex-1 sm:max-w-sm">
                        <Search
                            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 size-4 text-muted-foreground"
                            aria-hidden="true"
                        />
                        <Input
                            value={globalFilter}
                            onChange={(event) => table.setGlobalFilter(event.target.value)}
                            placeholder={searchPlaceholder}
                            aria-label={`${ariaLabel} search`}
                            className="pl-8"
                        />
                    </label>
                ) : null}
                {toolbarStart}
                {showDensityToggle ? (
                    <div className="inline-flex rounded-md border border-border p-0.5" aria-label="Table density">
                        {(["compact", "comfortable"] as const).map((value) => (
                            <Button
                                key={value}
                                variant={density === value ? "secondary" : "ghost"}
                                aria-pressed={density === value}
                                onClick={() => {
                                    if (densityProp === undefined) setInternalDensity(value);
                                    onDensityChange?.(value);
                                }}
                                type="button"
                            >
                                {value === "compact" ? "Compact" : "Comfortable"}
                            </Button>
                        ))}
                    </div>
                ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
                {toolbarEnd}
                {enableColumnVisibility ? (
                    <Popover>
                        <PopoverTrigger
                            render={<Button variant="outline" size="icon" aria-label="Column visibility" />}
                        >
                            <SlidersHorizontal />
                        </PopoverTrigger>
                        <PopoverContent align="end" className="w-52 p-2">
                            {table.getAllLeafColumns().map((column) => (
                                <label key={column.id} className="flex items-center gap-2 p-1 text-sm/5">
                                    <Checkbox
                                        checked={column.getIsVisible()}
                                        disabled={!column.getCanHide()}
                                        onCheckedChange={(checked) => column.toggleVisibility(checked)}
                                    />
                                    {column.id}
                                </label>
                            ))}
                        </PopoverContent>
                    </Popover>
                ) : null}
                {csvFileName || onExport ? (
                    <Button variant="outline" onClick={exportRows} type="button">
                        <Download />
                        Export CSV
                    </Button>
                ) : null}
            </div>
        </div>
    );
}

function DataTableHeader<T>({
    table,
    enableExpanding,
    enableRowSelection,
    stickyFirstColumn,
    enableColumnResizing,
    stickyHeader,
}: {
    table: TanStackTable<T>;
    enableExpanding: boolean;
    enableRowSelection: boolean;
    stickyFirstColumn: boolean;
    enableColumnResizing: boolean;
    stickyHeader: boolean;
}) {
    return (
        <TableHeader className={cn("bg-muted/60", stickyHeader && "sticky top-0 z-(--z-sticky) bg-muted/95")}>
            {table.getHeaderGroups().map((headerGroup, groupIndex) => (
                <TableRow key={headerGroup.id}>
                    {groupIndex === 0 && enableExpanding ? (
                        <TableHead scope="col" rowSpan={table.getHeaderGroups().length} className="w-10 px-2" />
                    ) : null}
                    {groupIndex === 0 && enableRowSelection ? (
                        <TableHead scope="col" rowSpan={table.getHeaderGroups().length} className="w-10 px-2">
                            <Checkbox
                                aria-label="Select all rows"
                                checked={table.getIsAllRowsSelected()}
                                indeterminate={table.getIsSomeRowsSelected()}
                                onCheckedChange={(checked) => table.toggleAllRowsSelected(checked)}
                            />
                        </TableHead>
                    ) : null}
                    {headerGroup.headers.map((header) => (
                        <DataTableHeaderCell
                            key={header.id}
                            header={header}
                            table={table}
                            stickyFirstColumn={stickyFirstColumn}
                            enableColumnResizing={enableColumnResizing}
                        />
                    ))}
                </TableRow>
            ))}
        </TableHeader>
    );
}

function DataTableBodyRows<T>({
    table,
    enableExpanding,
    enableRowSelection,
    stickyFirstColumn,
    selectedRowId,
    onRowClick,
    renderSubComponent,
    colSpan,
}: {
    table: TanStackTable<T>;
    enableExpanding: boolean;
    enableRowSelection: boolean;
    stickyFirstColumn: boolean;
    selectedRowId: string | null | undefined;
    onRowClick?: (row: T) => void;
    renderSubComponent?: (row: T) => ReactNode;
    colSpan: number;
}) {
    return (
        <TableBody>
            {table.getRowModel().rows.map((row) => (
                <Fragment key={row.id}>
                    <TableRow
                        key={row.id}
                        onClick={(event) => {
                            if (
                                event.target instanceof Element &&
                                event.target.closest("button, a, input, select, textarea, label")
                            )
                                return;
                            onRowClick?.(row.original);
                        }}
                        className="border-b border-border hover:bg-muted/30"
                        data-selected={selectedRowId === row.id}
                        aria-selected={selectedRowId === row.id || row.getIsSelected()}
                    >
                        {enableExpanding ? (
                            <TableCell className="px-2">
                                <Button
                                    variant="ghost"
                                    size="icon-sm"
                                    aria-label={row.getIsExpanded() ? "Collapse row" : "Expand row"}
                                    onClick={row.getToggleExpandedHandler()}
                                    type="button"
                                >
                                    {row.getIsExpanded() ? <ChevronDown /> : <ChevronRight />}
                                </Button>
                            </TableCell>
                        ) : null}
                        {enableRowSelection ? (
                            <TableCell className="px-2">
                                <Checkbox
                                    aria-label={`Select row ${row.id}`}
                                    checked={row.getIsSelected()}
                                    disabled={!row.getCanSelect()}
                                    onCheckedChange={(checked) => row.toggleSelected(checked)}
                                />
                            </TableCell>
                        ) : null}
                        {row.getVisibleCells().map((cell) => (
                            <TableCell
                                key={cell.id}
                                className={
                                    stickyFirstColumn && cell.column.getIndex() === 0
                                        ? "sticky left-0 bg-card"
                                        : "align-top"
                                }
                            >
                                {flexRender(cell.column.columnDef.cell, cell.getContext())}
                            </TableCell>
                        ))}
                    </TableRow>
                    {row.getIsExpanded() ? (
                        <TableRow key={`${row.id}-expanded`}>
                            <TableCell colSpan={colSpan} className="bg-muted/20 p-3">
                                {renderSubComponent?.(row.original)}
                            </TableCell>
                        </TableRow>
                    ) : null}
                </Fragment>
            ))}
        </TableBody>
    );
}

function DataTableFooter<T>({
    table,
    resultCount,
    pagination,
    pageSizeOptions,
}: {
    table: TanStackTable<T>;
    resultCount: number;
    pagination: PaginationState;
    pageSizeOptions: number[];
}) {
    return (
        <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center text-sm/5">
            <span className="text-muted-foreground">
                {resultCount} result{resultCount === 1 ? "" : "s"}
            </span>
            <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-1">
                    Rows{" "}
                    <NativeSelect
                        value={pagination.pageSize}
                        onChange={(event) => table.setPageSize(Number(event.target.value))}
                        className="md:h-8 md:[--control-padding-x:0.25rem] md:[--control-padding-y:0.25rem]"
                    >
                        {pageSizeOptions.map((size) => (
                            <option key={size} value={size}>
                                {size}
                            </option>
                        ))}
                    </NativeSelect>
                </label>
                <Button
                    variant="outline"
                    disabled={!table.getCanPreviousPage()}
                    onClick={() => table.previousPage()}
                    type="button"
                >
                    Previous
                </Button>
                <span>
                    Page {pagination.pageIndex + 1} of {Math.max(1, table.getPageCount())}
                </span>
                <Button
                    variant="outline"
                    disabled={!table.getCanNextPage()}
                    onClick={() => table.nextPage()}
                    type="button"
                >
                    Next
                </Button>
            </div>
        </div>
    );
}

function makeControlledHandler<T>(
    controlled: T | undefined,
    internal: T,
    onControlledChange: ((value: T) => void) | undefined,
    setInternal: (value: T) => void,
) {
    return (updater: T | ((previous: T) => T)) => {
        const next = resolveUpdater(updater, controlled ?? internal);
        onControlledChange?.(next);
        if (controlled === undefined) setInternal(next);
    };
}

function rowModels(manualPagination: boolean, manualFiltering: boolean) {
    return {
        getFilteredRowModel: manualFiltering ? undefined : getFilteredRowModel(),
        getPaginationRowModel: manualPagination ? undefined : getPaginationRowModel(),
    };
}

// ESLint's complexity rule counts optional-property defaults and optional
// chaining; this generic table legitimately has ~19 optional props. The logic
// is decomposed into focused sub-components/hooks below.
// eslint-disable-next-line complexity
function useDataTable<T>(props: AdvancedDataTableProps<T>) {
    const {
        data,
        columns,
        getRowId,
        enableSorting = true,
        enableRowSelection = false,
        enableColumnResizing = true,
        enableExpanding = false,
        renderSubComponent,
        manualPagination = false,
        manualFiltering = false,
        pageCount,
        pageSizeOptions = [10, 25, 50],
        density: densityProp,
        globalFilter: globalFilterProp,
        onGlobalFilterChange,
        selectedRowIds,
        onSelectedRowIdsChange,
        pagination: paginationProp,
        onPaginationChange,
    } = props;
    const [internalFilter, setInternalFilter] = useState("");
    const [sorting, setSorting] = useState<SortingState>([]);
    const [columnVisibility, setColumnVisibility] = useState<VisibilityState>({});
    const [rowSelection, setRowSelection] = useState<RowSelectionState>({});
    const [expanded, setExpanded] = useState<ExpandedState>({});
    const [internalDensity, setInternalDensity] = useState<"compact" | "comfortable">("compact");
    const [internalPagination, setInternalPagination] = useState<PaginationState>({
        pageIndex: 0,
        pageSize: pageSizeOptions[0] ?? 25,
    });
    const globalFilter = globalFilterProp ?? internalFilter;
    const pagination = paginationProp ?? internalPagination;
    const density = densityProp ?? internalDensity;

    // eslint-disable-next-line react-hooks/incompatible-library
    const table = useReactTable(
        buildTableOptions({
            data,
            columns,
            getRowId,
            sorting,
            globalFilter,
            columnVisibility,
            expanded,
            pagination,
            rowSelection: selectedRowIds ?? rowSelection,
            enableSorting,
            enableRowSelection,
            enableColumnResizing,
            enableExpanding,
            renderSubComponent,
            manualPagination,
            manualFiltering,
            pageCount,
            onGlobalFilter: makeControlledHandler(
                globalFilterProp,
                internalFilter,
                onGlobalFilterChange,
                setInternalFilter,
            ),
            onRowSelection: makeControlledHandler(
                selectedRowIds,
                rowSelection,
                onSelectedRowIdsChange,
                setRowSelection,
            ) as OnChangeFn<RowSelectionState>,
            onPagination: makeControlledHandler(
                paginationProp,
                internalPagination,
                onPaginationChange,
                setInternalPagination,
            ) as OnChangeFn<PaginationState>,
            onSorting: setSorting,
            onColumnVisibility: setColumnVisibility,
            onExpanded: setExpanded,
        }),
    );

    return { table, globalFilter, pagination, density, setInternalDensity };
}

function buildTableOptions<T>(o: {
    data: T[];
    columns: ColumnDef<T, any>[];
    getRowId?: AdvancedDataTableProps<T>["getRowId"];
    sorting: SortingState;
    globalFilter: string;
    columnVisibility: VisibilityState;
    expanded: ExpandedState;
    pagination: PaginationState;
    rowSelection: RowSelectionState;
    enableSorting: boolean;
    enableRowSelection: boolean;
    enableColumnResizing: boolean;
    enableExpanding: boolean;
    renderSubComponent?: (row: T) => ReactNode;
    manualPagination: boolean;
    manualFiltering: boolean;
    pageCount?: number;
    onGlobalFilter: OnChangeFn<string>;
    onRowSelection: OnChangeFn<RowSelectionState>;
    onPagination: OnChangeFn<PaginationState>;
    onSorting: OnChangeFn<SortingState>;
    onColumnVisibility: OnChangeFn<VisibilityState>;
    onExpanded: OnChangeFn<ExpandedState>;
}) {
    return {
        data: o.data,
        columns: o.columns,
        getRowId: o.getRowId,
        state: {
            sorting: o.sorting,
            globalFilter: o.globalFilter,
            columnVisibility: o.columnVisibility,
            rowSelection: o.rowSelection,
            expanded: o.expanded,
            pagination: o.pagination,
        },
        onSortingChange: o.onSorting,
        onGlobalFilterChange: o.onGlobalFilter,
        onColumnVisibilityChange: o.onColumnVisibility,
        onRowSelectionChange: o.onRowSelection,
        onExpandedChange: o.onExpanded,
        onPaginationChange: o.onPagination,
        enableSorting: o.enableSorting,
        enableRowSelection: o.enableRowSelection,
        enableColumnResizing: o.enableColumnResizing,
        columnResizeMode: "onEnd" as const,
        getRowCanExpand: () => Boolean(o.enableExpanding) && Boolean(o.renderSubComponent),
        getCoreRowModel: getCoreRowModel(),
        ...rowModels(o.manualPagination, o.manualFiltering),
        getSortedRowModel: getSortedRowModel(),
        getExpandedRowModel: getExpandedRowModel(),
        manualPagination: o.manualPagination,
        pageCount: o.manualPagination ? o.pageCount : undefined,
    };
}

// eslint-disable-next-line complexity
export function AdvancedDataTable<T>({
    ariaLabel,
    loading = false,
    searchable = true,
    searchPlaceholder = "Search rows…",
    emptyTitle = "No rows",
    emptyDescription = "Nothing to show yet.",
    emptyAction,
    emptyIcon,
    enableRowSelection = false,
    enableExpanding = false,
    stickyHeader = true,
    stickyFirstColumn = false,
    ...props
}: AdvancedDataTableProps<T>) {
    const { table, globalFilter, pagination, density, setInternalDensity } = useDataTable({
        ariaLabel,
        enableRowSelection,
        enableExpanding,
        ...props,
    });
    const exportRows = () => {
        if (props.onExport) return props.onExport(table.getRowModel().rows.map((row) => row.original));
        if (props.csvFileName) {
            const rows =
                props.manualPagination || props.manualFiltering
                    ? table.getRowModel().rows
                    : table.getFilteredRowModel().rows;
            downloadCsvFromRows(table.getVisibleLeafColumns(), rows, props.csvFileName);
        }
    };
    const hasRows = table.getRowModel().rows.length > 0;
    const colSpan = table.getVisibleLeafColumns().length + (enableRowSelection ? 1 : 0) + (enableExpanding ? 1 : 0);
    const resultCount = props.totalCount ?? table.getFilteredRowModel().rows.length;

    return (
        <section className="space-y-2" aria-label={ariaLabel}>
            <DataTableToolbar
                table={table}
                ariaLabel={ariaLabel}
                searchable={searchable}
                searchPlaceholder={searchPlaceholder}
                globalFilter={globalFilter}
                showDensityToggle={props.showDensityToggle}
                density={density}
                onDensityChange={props.onDensityChange}
                densityProp={props.density}
                setInternalDensity={setInternalDensity}
                enableColumnVisibility={props.enableColumnVisibility}
                csvFileName={props.csvFileName}
                onExport={props.onExport}
                exportRows={exportRows}
                toolbarStart={props.toolbarStart}
                toolbarEnd={props.toolbarEnd}
            />
            {props.error ? (
                <div
                    role="alert"
                    className="rounded-lg border border-destructive/30 bg-destructive-soft p-3 text-sm/5 text-destructive-deep"
                >
                    {props.error}
                </div>
            ) : null}
            {loading ? (
                <div className="space-y-2" aria-busy="true">
                    <Skeleton className="h-10 w-full" />
                    <Skeleton className="h-52 w-full" />
                </div>
            ) : !hasRows ? (
                <EmptyState
                    title={emptyTitle}
                    description={emptyDescription}
                    action={emptyAction}
                    icon={emptyIcon ?? <Inbox aria-hidden="true" />}
                />
            ) : (
                <div className="overflow-x-auto rounded-md border border-border">
                    <Table density={density} aria-label={ariaLabel} aria-busy={loading}>
                        <DataTableHeader
                            table={table}
                            enableExpanding={enableExpanding}
                            enableRowSelection={enableRowSelection}
                            stickyFirstColumn={stickyFirstColumn}
                            enableColumnResizing={props.enableColumnResizing ?? true}
                            stickyHeader={stickyHeader}
                        />
                        <DataTableBodyRows
                            table={table}
                            enableExpanding={enableExpanding}
                            enableRowSelection={enableRowSelection}
                            stickyFirstColumn={stickyFirstColumn}
                            selectedRowId={props.selectedRowId}
                            onRowClick={props.onRowClick}
                            renderSubComponent={props.renderSubComponent}
                            colSpan={colSpan}
                        />
                    </Table>
                </div>
            )}
            <DataTableFooter
                table={table}
                resultCount={resultCount}
                pagination={pagination}
                pageSizeOptions={props.pageSizeOptions ?? [10, 25, 50]}
            />
        </section>
    );
}
