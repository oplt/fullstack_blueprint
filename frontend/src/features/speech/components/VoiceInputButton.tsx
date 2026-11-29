import { useState } from "react";
import { useTranslation } from "react-i18next";
import { MicIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
    DialogTrigger,
} from "@/components/ui/dialog";
import type { SpeechLimits } from "@/shared/speech/types";
import { AudioRecorder } from "./AudioRecorder";

type Props = {
    enabled: boolean;
    disabled?: boolean;
    onTranscript: (text: string) => void;
    limits?: SpeechLimits;
};

export function VoiceInputButton({ enabled, disabled, onTranscript, limits }: Props) {
    const { t } = useTranslation();
    const [open, setOpen] = useState(false);
    if (!enabled) return null;
    return (
        <Dialog open={open} onOpenChange={setOpen}>
            <DialogTrigger
                render={
                    <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        disabled={disabled}
                        aria-label={t("speech.voiceInput", { defaultValue: "Voice input" })}
                    />
                }
            >
                <MicIcon />
            </DialogTrigger>
            <DialogContent>
                <DialogHeader>
                    <DialogTitle>{t("speech.dialogTitle", { defaultValue: "Voice input" })}</DialogTitle>
                    <DialogDescription>
                        {t("speech.dialogDescription", {
                            defaultValue:
                                "Record up to 60 seconds. Selecting Transcribe sends your recording to the configured AI provider. Review the text before inserting it.",
                        })}
                    </DialogDescription>
                </DialogHeader>
                {open && (
                    <AudioRecorder
                        limits={limits}
                        onCancel={() => setOpen(false)}
                        onTranscript={(text) => {
                            onTranscript(text);
                            setOpen(false);
                        }}
                    />
                )}
            </DialogContent>
        </Dialog>
    );
}
