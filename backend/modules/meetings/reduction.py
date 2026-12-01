"""Bounded chronological reduction before applying aggregate output limits."""

from __future__ import annotations

import json

from backend.core.vectors import estimate_tokens
from backend.modules.ai.contracts import AiMessage, AiMessageRole, AiProviderRequest
from backend.modules.meetings.analysis_contracts import MeetingAnalysis
from backend.modules.meetings.analysis_prompts import MEETING_RECONCILIATION_PROMPT
from backend.modules.meetings.evidence import validate_candidates
from backend.modules.meetings.reconciliation import _preserve_missing_candidates, _request_size


async def reduce_parts(  # noqa: PLR0913 - explicit model and budget contract
    parts,
    *,
    gateway,
    model,
    provider_key,
    segments,
    max_tokens,
    max_output_tokens,
    count_tokens=estimate_tokens,
):
    """Reduce adjacent extraction results; every round strictly reduces part count."""

    while len(parts) > 1:
        reduced = []
        for offset in range(0, len(parts), 2):
            batch = parts[offset : offset + 2]
            if len(batch) == 1:
                reduced.extend(batch)
                continue
            ids = {
                ref.segment_id
                for part in batch
                for item in [*part.decisions, *part.commitments]
                for ref in item.evidence
            }
            request = AiProviderRequest(
                model=model,
                messages=[
                    AiMessage(role=AiMessageRole.SYSTEM, content=MEETING_RECONCILIATION_PROMPT),
                    AiMessage(
                        role=AiMessageRole.USER,
                        content=json.dumps(
                            {
                                "analyses": [part.model_dump(mode="json") for part in batch],
                                "canonical_evidence": [
                                    segment for segment in segments if str(segment["id"]) in ids
                                ],
                            },
                            ensure_ascii=False,
                        ),
                    ),
                ],
                response_format="json",
                structured_schema=MeetingAnalysis.model_json_schema(),
                max_output_tokens=max_output_tokens,
                metadata={"provider_key": provider_key},
            )
            if _request_size(request, count_tokens) > max_tokens:
                raise ValueError("Chronological reduction cannot fit the model budget")
            response = await gateway.generate(request)
            result = MeetingAnalysis.model_validate(
                response.output_json
                if response.output_json is not None
                else json.loads(response.output_text)
            )
            validate_candidates([*result.decisions, *result.commitments], segments)
            for part in batch:
                _preserve_missing_candidates(result, part)
            for field in ("topics", "open_questions", "risks"):
                values = [value for part in batch for value in getattr(part, field)]
                setattr(result, field, list(dict.fromkeys([*values, *getattr(result, field)])))
            if any(part.summary for part in batch) and not result.summary:
                raise ValueError("Reduction omitted the meeting summary")
            # Revalidate bounds after restoring candidates omitted by the model.
            reduced.append(MeetingAnalysis.model_validate(result.model_dump(mode="json")))
        parts = reduced
    return parts[0]
