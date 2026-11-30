import { useEffect, useRef, useState } from "react";
import { Upload, X } from "lucide-react";
import { Button } from "./button";

function matchesAccept(file: File, accepted: string[]): boolean {
    if (!accepted.length) return true;
    return accepted.some((type) => {
        if (type.startsWith(".")) return file.name.toLowerCase().endsWith(type);
        if (type.endsWith("/*")) return file.type.startsWith(type.slice(0, -1));
        return file.type === type;
    });
}

type UploadSelection = { error: string | null; files: File[] };

function selectFiles(
    incoming: FileList | File[],
    current: File[],
    options: { multiple: boolean; accept?: string; maxFiles?: number; maxSizeBytes: number },
): UploadSelection {
    const next = Array.from(incoming);
    const accepted =
        options.accept
            ?.split(",")
            .map((item) => item.trim().toLowerCase())
            .filter(Boolean) ?? [];
    const limit = options.maxFiles ?? (options.multiple ? 10 : 1);
    const sizeLabel = `${Math.round(options.maxSizeBytes / 1024 / 1024)} MB`;

    const typeMismatch = next.filter((file) => !matchesAccept(file, accepted));
    if (typeMismatch.length)
        return {
            error: `${typeMismatch.length} of ${next.length} file(s) were rejected: unsupported file type.`,
            files: current,
        };

    const oversized = next.filter((file) => file.size > options.maxSizeBytes);
    if (oversized.length)
        return {
            error: `${oversized.length} of ${next.length} file(s) exceed the ${sizeLabel} limit.`,
            files: current,
        };

    const combined = options.multiple ? [...current, ...next] : next;
    const overflow = combined.length - limit;
    return {
        error: overflow > 0 ? `${overflow} file(s) were not added: the limit is ${limit} file(s).` : null,
        files: combined.slice(0, limit),
    };
}

export function FileUploader({
    files = [],
    onFilesChange,
    accept,
    multiple = false,
    maxFiles,
    maxSizeBytes = 25 * 1024 * 1024,
    disabled = false,
}: {
    files?: File[];
    onFilesChange: (files: File[]) => void;
    accept?: string;
    multiple?: boolean;
    maxFiles?: number;
    maxSizeBytes?: number;
    disabled?: boolean;
}) {
    const inputRef = useRef<HTMLInputElement>(null);
    const [error, setError] = useState<string | null>(null);
    const sizeLabel = `${Math.round(maxSizeBytes / 1024 / 1024)} MB`;
    const addFiles = (incoming: FileList | File[]) => {
        if (disabled) return;
        const result = selectFiles(incoming, files, { multiple, accept, maxFiles, maxSizeBytes });
        setError(result.error);
        onFilesChange(result.files);
    };
    return (
        <div className="space-y-2">
            <Button
                type="button"
                variant="outline"
                disabled={disabled}
                className="h-auto min-h-32 w-full flex-col gap-2 rounded-lg border-dashed bg-muted/20 p-6 text-center whitespace-normal hover:bg-muted/40"
                onClick={() => inputRef.current?.click()}
                onDragOver={(event) => event.preventDefault()}
                onDrop={(event) => {
                    event.preventDefault();
                    addFiles(event.dataTransfer.files);
                }}
            >
                <Upload className="size-5 text-muted-foreground" aria-hidden="true" />
                <span className="text-sm/5 tracking-[-0.28px] font-medium">
                    Choose {multiple ? "files" : "a file"} or drag them here
                </span>
                <span className="text-xs text-muted-foreground">
                    {accept ?? "Any supported file"} · up to {sizeLabel}
                </span>
            </Button>
            <input
                ref={inputRef}
                className="sr-only"
                type="file"
                accept={accept}
                multiple={multiple}
                disabled={disabled}
                onChange={(event) => {
                    if (event.target.files) addFiles(event.target.files);
                    event.target.value = "";
                }}
            />
            {error ? (
                <p role="alert" className="text-sm/5 text-destructive-deep">
                    {error}
                </p>
            ) : null}
            {files.length ? (
                <ul className="space-y-1" aria-label="Selected files">
                    {files.map((file, index) => (
                        <li
                            key={`${file.name}-${file.lastModified}-${index}`}
                            className="flex items-center justify-between rounded-lg border border-border px-3 py-2 text-sm/5"
                        >
                            <span className="min-w-0 truncate">{file.name}</span>
                            <Button
                                type="button"
                                variant="ghost"
                                aria-label={`Remove ${file.name}`}
                                onClick={() => onFilesChange(files.filter((_item, itemIndex) => itemIndex !== index))}
                                disabled={disabled}
                            >
                                <X />
                            </Button>
                        </li>
                    ))}
                </ul>
            ) : null}
        </div>
    );
}

function previewUrl(file: File): string | null {
    return file.type.startsWith("image/") ? URL.createObjectURL(file) : null;
}

export function FilePreview({ file, className }: { file: File; className?: string }) {
    const [state, setState] = useState(() => ({ file, url: previewUrl(file) }));
    if (state.file !== file) {
        if (state.url) URL.revokeObjectURL(state.url);
        setState({ file, url: previewUrl(file) });
    }
    useEffect(
        () => () => {
            if (state.url) URL.revokeObjectURL(state.url);
        },
        [state.url],
    );
    if (file.type.startsWith("image/")) {
        return state.url ? (
            <img src={state.url} alt={file.name} className={className ?? "max-h-48 rounded-lg object-contain"} />
        ) : null;
    }
    return (
        <div className={className ?? "rounded-lg border border-border p-3 text-sm/5"}>
            {file.name} · {Math.ceil(file.size / 1024)} KB
        </div>
    );
}
