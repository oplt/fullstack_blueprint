"""Run from repository root after copying the ZIP's frontend/ files into it.
Pass the path to chat-design.css.append if it is not in the repository root.
"""
from pathlib import Path
import sys

root = Path.cwd()
css_append = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "chat-design.css.append"
changes = {}

def replace_once(path, old, new):
    p = root / path
    text = changes.get(p, p.read_text())
    if new in text:
        return
    if text.count(old) != 1:
        raise SystemExit(f"Cannot safely patch {path}; expected exactly one matching anchor. No existing files changed.")
    changes[p] = text.replace(old, new, 1)

replace_once("frontend/src/features/ai/workspace/streaming.ts", "\nasync function* readSseFrames(", "\nexport async function* readSseFrames(")
replace_once("frontend/src/features/ai/AiStudioPage.tsx", 'import { useAiStudioView } from "./useAiStudioView";', 'import { useAiStudioView } from "./useAiStudioView";\nimport { AiChatWindow } from "./workspace/AiChatWindow";')
replace_once("frontend/src/features/ai/AiStudioPage.tsx", "            <AiStudioMetrics model={m} ragEnabled={ragEnabled} />", '            <AiChatWindow speechEnabled={platform?.available_features?.includes("speech") === true || import.meta.env.VITE_STT_ENABLED === "true"} />\n            <AiStudioMetrics model={m} ragEnabled={ragEnabled} />')
css = root / "frontend/src/index.css"
source = css.read_text()
if ".ui-ai-chat-composer {" not in source:
    changes[css] = source.rstrip() + "\n\n" + css_append.read_text()
design = root / "DESIGN.md"
source = design.read_text()
heading = "## AI assistant composer"
if heading not in source:
    changes[design] = source.rstrip() + "\n\n" + heading + "\n\nThe assistant uses an inline composer, an editable transcript, a centered live waveform, a teal circular send action, and a red circular stop action. The screenshot-specific dark surface (#252525), greeting (#171717), teal (#14958d; light theme #087d75), and stop red (#d82323) are scoped to the chat recipe in index.css; the application-wide primary and surface tokens remain unchanged. The recorder replaces the input temporarily and never sends a chat prompt automatically. Reuse existing typography, spacing, radii and shared buttons.\n"
for p, content in changes.items():
    p.write_text(content)
    print(f"Updated {p.relative_to(root)}")
