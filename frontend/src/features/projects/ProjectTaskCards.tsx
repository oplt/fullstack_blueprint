import type { ChangeEvent, MouseEvent } from "react";
import { FormField } from "@/components/ui/form-field";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { AdvancedSettings } from "../../components/ui/AdvancedSettings";
import { GripVertical } from "lucide-react";
import type { ProjectTask, ProjectTaskStatus } from "@/features/projects/api";
import { formatDateTime } from "@/lib/formatters";
import { TASK_STATUS_OPTIONS } from "./projectTaskModel";

function TaskNotes({ description }: { description: string | null }) {
    const text = description || "No task notes yet.";
    const long = text.length > 220;
    return (
        <>
            <p
                className={
                    long
                        ? "line-clamp-3 break-words text-sm/5 text-muted-foreground"
                        : "break-words text-sm/5 text-muted-foreground"
                }
            >
                {text}
            </p>
            {long && (
                <AdvancedSettings title="Full task notes">
                    <p className="whitespace-pre-wrap break-words pt-2 text-sm/5 text-muted-foreground">{text}</p>
                </AdvancedSettings>
            )}
        </>
    );
}
function Meta({ task }: { task: ProjectTask }) {
    return (
        <div className="flex flex-wrap gap-2">
            <Badge variant="outline">
                {TASK_STATUS_OPTIONS.find((option) => option.value === task.status)?.label ?? task.status}
            </Badge>
            <Badge variant="outline">{task.priority}</Badge>
            {task.assignee && <Badge variant="outline">{task.assignee.full_name ?? task.assignee.email}</Badge>}
            {task.due_date && <Badge variant="outline">Due {formatDateTime(task.due_date)}</Badge>}
        </div>
    );
}
type BoardProps = {
    task: ProjectTask;
    selected: boolean;
    isDragging: boolean;
    onSelect: () => void;
    onDragStart: () => void;
    onDropBefore: () => void;
    onMove: (status: ProjectTaskStatus) => void;
};
export function TaskBoardCard({ task, selected, isDragging, onSelect, onDragStart, onDropBefore, onMove }: BoardProps) {
    return (
        <Card
            size="sm"
            className="min-w-0 cursor-grab data-[dragging=true]:opacity-75 data-[selected=true]:border-primary data-[selected=true]:bg-primary/10"
            data-selected={selected}
            data-dragging={isDragging}
            draggable
            onClick={onSelect}
            onDragStart={(event) => {
                event.dataTransfer.setData("text/plain", task.id);
                event.dataTransfer.effectAllowed = "move";
                onDragStart();
            }}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => {
                event.preventDefault();
                event.stopPropagation();
                onDropBefore();
            }}
        >
            <CardContent className="flex flex-col gap-3">
                <div className="flex items-center justify-between gap-2">
                    <Button
                        variant="link"
                        className="h-auto min-h-(--control-height) min-w-0 justify-start whitespace-normal px-0 text-left text-sm/5 tracking-[-0.28px] font-medium"
                        onClick={(event) => {
                            event.stopPropagation();
                            onSelect();
                        }}
                        type="button"
                    >
                        {task.title}
                    </Button>
                    <GripVertical aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
                </div>
                <TaskNotes description={task.description} />
                <Meta task={task} />
                <FormField
                    as="select"
                    label="Move to"
                    value=""
                    onClick={(event: MouseEvent<HTMLSelectElement>) => event.stopPropagation()}
                    onChange={(event: ChangeEvent<HTMLSelectElement>) => {
                        event.stopPropagation();
                        if (event.target.value) onMove(event.target.value as ProjectTaskStatus);
                    }}
                    aria-label={`Move ${task.title} to another column`}
                >
                    <option value="" disabled>
                        Select status
                    </option>
                    {TASK_STATUS_OPTIONS.filter((option) => option.value !== task.status).map((option) => (
                        <option key={option.value} value={option.value}>
                            {option.label}
                        </option>
                    ))}
                </FormField>
            </CardContent>
        </Card>
    );
}
export function TaskListCard({
    task,
    selected,
    onSelect,
}: {
    task: ProjectTask;
    selected: boolean;
    onSelect: () => void;
}) {
    return (
        <Card
            size="sm"
            className="min-w-0 cursor-pointer data-[selected=true]:border-primary data-[selected=true]:bg-primary/10"
            data-selected={selected}
            onClick={onSelect}
        >
            <CardContent className="flex flex-col gap-3">
                <div className="flex flex-col justify-between gap-2 md:flex-row">
                    <div className="min-w-0">
                        <Button
                            variant="link"
                            className="h-auto min-h-(--control-height) min-w-0 justify-start whitespace-normal px-0 text-left text-sm/5 tracking-[-0.28px] font-medium"
                            onClick={(event) => {
                                event.stopPropagation();
                                onSelect();
                            }}
                            type="button"
                        >
                            {task.title}
                        </Button>
                        <TaskNotes description={task.description} />
                    </div>
                    <span className="shrink-0 text-xs/4 text-muted-foreground">
                        Updated {formatDateTime(task.updated_at)}
                    </span>
                </div>
                <Meta task={task} />
            </CardContent>
        </Card>
    );
}
