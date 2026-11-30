import { useId } from "react";
import { useTranslation } from "react-i18next";
import { NativeSelect } from "@/components/ui/native-select";
import type { AssistantIntentMode } from "./AiAssistantContext";
import type { AssistantCapabilities } from "./useAssistantCapabilities";

export type RetrievalMode = "auto" | "required" | "disabled";

type Props = {
    value: RetrievalMode;
    onChange: (mode: RetrievalMode) => void;
    intentMode: AssistantIntentMode;
    onIntentModeChange: (mode: AssistantIntentMode) => void;
    capabilities?: AssistantCapabilities;
    disabled?: boolean;
    externalSelected?: boolean;
};

/** Retrieval preference remains separate from semantic intent selection. */
export function AssistantModeSelector({
    value,
    onChange,
    intentMode,
    onIntentModeChange,
    capabilities,
    disabled,
    externalSelected,
}: Props) {
    const { t } = useTranslation();
    const hintId = useId();
    const unified = Boolean(capabilities?.intent_modes?.length);
    const selected = capabilities?.intent_modes.find((mode) => mode.id === intentMode);
    const modeReason = selected && !selected.supported ? selected.reason : null;
    return (
        <div className="min-w-0 flex-1 space-y-1">
            <div className="flex min-w-0 flex-wrap gap-2">
                {unified && capabilities ? (
                    <NativeSelect
                        className="w-full max-w-48 text-sm"
                        aria-label={t("ai.assistant.intentMode", { defaultValue: "Assistant mode" })}
                        aria-describedby={hintId}
                        value={intentMode}
                        disabled={disabled}
                        onChange={(event) => {
                            const next = event.currentTarget.value as AssistantIntentMode;
                            const option = capabilities.intent_modes.find((mode) => mode.id === next);
                            if (option?.supported) onIntentModeChange(next);
                        }}
                    >
                        {capabilities.intent_modes.map((mode) => (
                            <option key={mode.id} value={mode.id} disabled={!mode.supported}>
                                {mode.label}
                                {!mode.supported && mode.reason ? ` — ${mode.reason}` : ""}
                            </option>
                        ))}
                    </NativeSelect>
                ) : null}
                {!unified || intentMode === "auto" ? (
                    <NativeSelect
                        className="w-full max-w-48 text-sm"
                        aria-label={t("ai.chat.retrievalMode", { defaultValue: "Document retrieval" })}
                        aria-describedby={hintId}
                        value={externalSelected ? "disabled" : value}
                        disabled={disabled || externalSelected || intentMode !== "auto"}
                        onChange={(event) => {
                            const next = event.currentTarget.value;
                            if (next === "auto" || next === "required" || next === "disabled") onChange(next);
                        }}
                    >
                        <option value="auto">{t("ai.chat.retrievalAuto", { defaultValue: "Auto" })}</option>
                        <option value="required">{t("ai.assistant.documents", { defaultValue: "Documents" })}</option>
                        <option value="disabled">
                            {t("ai.assistant.retrievalOff", { defaultValue: "Retrieval off" })}
                        </option>
                    </NativeSelect>
                ) : null}
            </div>
            <span id={hintId} className="sr-only">
                {modeReason ??
                    t("ai.assistant.modeCompatibility", {
                        defaultValue:
                            "Assistant mode controls intent. Retrieval preference applies in Auto mode. External sources require explicit selection.",
                    })}
            </span>
        </div>
    );
}
