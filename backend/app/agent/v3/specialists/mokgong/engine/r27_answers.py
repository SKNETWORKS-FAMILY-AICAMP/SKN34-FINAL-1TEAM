"""Intent-specific, evidence-only answer assembly for R27."""

from __future__ import annotations

import re
from typing import Any

from . import generation, r23_review, r27_sources, validation
from .state_transitions import _COMMIT, _UNCERTAIN, _grounded_clause, _is_question

_COMPARISON = re.compile(r"비교|차이|대조|장단점|어느\s*쪽|어떤\s*쪽|\bvs\b", re.IGNORECASE)
_DOCUMENT_ARTIFACT = re.compile(
    r"서류|문서|성적서|인정서|증빙|시방서|인증서|증명서|품질관리서|납품확인서|설계도서"
)
_DRAWING_REQUEST = re.compile(
    r"(?:제출|요청|발급|작성|준비|제공|첨부|받|그리|제작|만들)(?:할|한|하는|하려는)?\s*"
    r"(?:평면도|단면도|상세도|배치도|천장도|도면|설계도|스케치)(?=\s|을|를|$)|"
    r"(?:평면도|단면도|상세도|배치도|천장도|도면|설계도|스케치)(?:을|를)?\s*"
    r"(?:제출|요청|발급|작성|준비|제공|첨부|받|그리|제작|만들)|"
    r"(?:평면도|단면도|상세도|배치도|천장도|도면|설계도|스케치)\s*(?:목록|종류)"
)
_GENERIC_DOCUMENT_ARTIFACT = re.compile(r"자료|제출물")
_REQUESTED_OUTPUT = re.compile(r"제출|요청|발급|작성|준비|제공|첨부|목록|필요|받")
_DOCUMENT_NEGATION_LINK = re.compile(
    r"아니고|아니라|아닌|아니지만|아닙니다|아니에요|아니다|아니었다|말고|"
    r"않고|않습니다|않아요|않을|않기로|"
    r"불필요|없고|없습니다|없어요|없음|"
    r"안\s*(?:하고|합니다|해요|할)"
)
_DOCUMENT_INTENTS = frozenset({"document", "documents"})
_PREP_INTENTS = frozenset({"prep", "inspection", "preparation"})
_DESIGN_CHECK_ROLES = frozenset(
    {"design_deliverable", "clearance_check", "sequence_check", "first_inspection"}
)
_PRECLOSE = re.compile(
    r"마감\s*전|마감|폐쇄|닫기|덮기|막기|천장\s*(?:닫|마감|폐쇄)|점검구|도배\s*전|작업\s*전|공정\s*전|시공\s*전"
)
_MOISTURE = re.compile(r"젖|물기|누수|결로|곰팡이|물방울|습기|젖음")
_CLAUSE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+|[;\n]+")


def _safe(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    masked = generation._mask_data(value)
    cleaned, _, _ = r23_review._strip_links(masked)
    return cleaned.strip() if isinstance(cleaned, str) else ""


def _intents(plan) -> set[str]:
    values = set(getattr(plan, "intents", []) or [])
    values.update(s.intent for s in getattr(plan, "subquestions", []) if getattr(s, "intent", None))
    return {str(v).lower() for v in values}


def _positive_document_clauses(text: str):
    for clause in _CLAUSE_SPLIT.split(text):
        parts = _DOCUMENT_NEGATION_LINK.split(clause)
        yield from parts[1:] if len(parts) > 1 else parts


def _has_document_output(text: str, artifact_pattern, output_pattern=_REQUESTED_OUTPUT) -> bool:
    return any(
        artifact_pattern.search(clause) and output_pattern.search(clause)
        for clause in _positive_document_clauses(text)
    )


def _has_drawing_request(text: str) -> bool:
    return any(_DRAWING_REQUEST.search(clause) for clause in _positive_document_clauses(text))


def _document_subquestion_ids(plan) -> set[str]:
    ids = {
        atom.subquestion_id
        for atom in getattr(plan, "atoms", []) or []
        if getattr(atom, "kind", "") == "facet" and getattr(atom, "role", "") == "document"
    }
    for sub in getattr(plan, "subquestions", []) or []:
        text = _safe(getattr(sub, "text", "") or getattr(sub, "request_quote", ""))
        intent = str(getattr(sub, "intent", "") or "").lower()
        if (
            _has_document_output(text, _DOCUMENT_ARTIFACT, _REQUESTED_OUTPUT)
            or _has_drawing_request(text)
            or (
                intent in _DOCUMENT_INTENTS
                and (_DOCUMENT_ARTIFACT.search(text) or _GENERIC_DOCUMENT_ARTIFACT.search(text))
            )
        ):
            ids.add(sub.id)
    return ids


def _document_requested(text: str, plan, intents: set[str], operation: str) -> bool:
    """R27 문서 facet 또는 긍정적인 산출물 요청을 사용한다."""
    has_document_role = any(
        getattr(atom, "kind", "") == "facet" and getattr(atom, "role", "") == "document"
        for atom in getattr(plan, "atoms", []) or []
    )
    if (
        has_document_role
        or _has_document_output(text, _DOCUMENT_ARTIFACT, _REQUESTED_OUTPUT)
        or _has_drawing_request(text)
    ):
        return True
    document_intent = bool(intents & _DOCUMENT_INTENTS) or operation in _DOCUMENT_INTENTS
    return document_intent and bool(
        _DOCUMENT_ARTIFACT.search(text) or _GENERIC_DOCUMENT_ARTIFACT.search(text)
    )


def _mixed_document_and_prep_request(plan, document_ids: set[str]) -> bool:
    """문서 요청과 준비 질문이 서로 다른 하위 질문일 때만 기본 답변 형식을 유지한다."""
    prep_ids = {
        sub.id
        for sub in getattr(plan, "subquestions", []) or []
        if str(getattr(sub, "intent", "") or "").lower() in _PREP_INTENTS
    }
    prep_ids.update(
        atom.subquestion_id
        for atom in getattr(plan, "atoms", []) or []
        if getattr(atom, "kind", "") == "facet" and getattr(atom, "role", "") in _DESIGN_CHECK_ROLES
    )
    return bool(document_ids and prep_ids - document_ids)


def _kind(request, plan, state) -> str | None:
    # Prior turns are not current observations. Historical moisture context
    # may be used only when the current requirement plan explicitly attributes
    # it to a root request atom as an unconfirmed user observation.
    text = request.question
    plan_observations = _plan_observations(plan)
    intents = _intents(plan)
    if getattr(plan, "question_frame_projection", False):
        from .question_plan import action_text, requirement_scope, substrate_precheck_query

        # 확정된 요청 목적이 답변 서식을 결정한다. 배경 관찰은 진단의
        # 조건일 수 있지만 독립 정의/재료 문의를 진단 요청으로 바꾸지 않는다.
        if intents and intents <= {"meaning", "material"}:
            return None
        text = " ".join(action_text(sub.request_quote) for sub in plan.subquestions)
        if "defect" in intents and (_MOISTURE.search(request.question) or plan_observations):
            return "moisture"
        if plan_observations and intents & _PREP_INTENTS:
            return "moisture"
        if any(
            substrate_precheck_query(plan, sub, requirement_scope(sub, plan))
            for sub in plan.subquestions
        ):
            return "moisture"
        if intents & {"compare", "comparison", "choose"}:
            return "comparison"
        operation = str(getattr(plan, "operation", "") or "").lower()
        if _document_requested(text, plan, intents, operation):
            if _mixed_document_and_prep_request(plan, _document_subquestion_ids(plan)):
                return None
            return "documents"
        if _PRECLOSE.search(text) and (intents & _PREP_INTENTS or operation == "prep"):
            return "preclose"
        return None
    if _MOISTURE.search(text) or plan_observations:
        return "moisture"
    if _COMPARISON.search(text) or intents & {"compare", "comparison", "choose"}:
        return "comparison"
    operation = str(getattr(plan, "operation", "") or "").lower()
    if _document_requested(text, plan, intents, operation):
        document_ids = _document_subquestion_ids(plan)
        if _mixed_document_and_prep_request(plan, document_ids):
            return None
        return "documents"
    if _PRECLOSE.search(text) and (intents & _PREP_INTENTS or operation == "prep"):
        return "preclose"
    return None


def _claim_lines(accepted, sources) -> tuple[dict[int, str], bool]:
    source_numbers = {source.id: i + 1 for i, source in enumerate(sources)}
    by_index: dict[int, str] = {}
    indices = list(accepted.accepted_indices)
    claims = list(accepted.claims)
    if len(indices) != len(claims) or len(indices) != len(set(indices)):
        return {}, False
    for index, claim in zip(indices, claims, strict=True):
        if not claim.evidence_ids or any(eid not in source_numbers for eid in claim.evidence_ids):
            return {}, False
        refs = ", ".join(str(source_numbers[eid]) for eid in dict.fromkeys(claim.evidence_ids))
        by_index[index] = f"{claim.text} [근거 {refs}]"
    return by_index, True


def _facet_groups(plan, coverage_rows, by_index):
    rows = {
        row.get("requirement_id"): row
        for row in coverage_rows or []
        if isinstance(row, dict) and isinstance(row.get("requirement_id"), str)
    }
    groups = []
    for atom in plan.atoms:
        if atom.kind != "facet":
            continue
        row = rows.get(atom.subquestion_id)
        details = row.get("r15_atoms", []) if isinstance(row, dict) else []
        detail = next(
            (
                d
                for d in details
                if isinstance(d, dict)
                and d.get("atom_id") == atom.id
                and d.get("kind") == "facet"
                and _safe(d.get("request_quote")) == _safe(atom.request_quote)
            ),
            None,
        )
        if detail is None:
            continue
        indices = detail.get("accepted_claim_indices", [])
        lines = list(dict.fromkeys(by_index[i] for i in indices if i in by_index))
        groups.append(
            {
                "atom_id": atom.id,
                "requirement_id": atom.subquestion_id,
                "quote": _safe(atom.request_quote),
                "status": detail.get("status", "unanswered"),
                "claim_indices": tuple(i for i in indices if isinstance(i, int)),
                "lines": lines,
            }
        )
    return groups


def _by_requirement(plan, accepted, by_index):
    out = []
    for sub in plan.subquestions:
        lines = [
            by_index[index]
            for index, claim in zip(
                accepted.accepted_indices,
                accepted.claims,
                strict=True,
            )
            if claim.subquestion_id == sub.id and index in by_index
        ]
        if lines:
            out.append((_safe(sub.text or sub.request_quote), list(dict.fromkeys(lines))))
    return out


def _plan_observations(plan) -> list[str]:
    out = []
    for atom in getattr(plan, "atoms", []) or []:
        if (
            getattr(atom, "kind", "") != "request"
            or getattr(atom, "relation", "root") != "root"
            or getattr(atom, "context_status", "") != "unconfirmed_user_observation"
        ):
            continue
        quote = _safe(getattr(atom, "context_quote", ""))
        if quote and _MOISTURE.search(quote) and quote not in out:
            out.append(quote)
    return out[:3]


def _moisture_observations(request, plan) -> list[str]:
    from . import evidence as ev

    # 상위에서 전달된 사용자 관찰은 질문 원자나 새 확정 사실이 아니다.
    context = [
        c
        for c in getattr(request, "context_conditions", ())
        if c in getattr(plan, "explicit_conditions", ())
        and not ev._qualified(c)
        and not re.search(
            r"(?:^|\s)안\s*젖|(?:젖|누수|결로|물기|습기|곰팡이|물방울|물자국).{0,12}없", c
        )
    ]
    candidates = [request.question, *_plan_observations(plan), *context]
    out = []
    for text in candidates:
        for clause in _CLAUSE_SPLIT.split(text):
            if _MOISTURE.search(clause):
                quote = _safe(clause)
                if quote and quote not in out:
                    out.append(quote)
            if len(out) >= 3:
                return out
    return out


def _legal_effect_bucket(value: Any) -> str:
    effects = [part.strip().lower() for part in str(value or "").split(";") if part.strip()]
    if not effects:
        return "unknown"
    buckets = set()
    for effect in effects:
        if effect == "required_by_law" or effect.startswith("mandatory_"):
            buckets.add("mandatory")
        elif effect in {"recommended_qa", "recommended_qa_not_legal_mandate"}:
            buckets.add("recommended")
        elif effect == "official_kict_manufacturing_site_inspection_scope_only":
            buckets.add("official_scope")
        else:
            buckets.add("unknown")
    return buckets.pop() if len(buckets) == 1 else "unknown"


def _claim_document_bucket(source_filter, atom, claim):
    if source_filter is None:
        return "unknown", ()
    facets = [
        facet
        for facet in getattr(source_filter, "facets", ())
        if facet.subquestion_id == atom.subquestion_id
        and _safe(facet.text) == _safe(atom.request_quote)
    ]
    if len(facets) != 1:
        return "unknown", ()
    facet_id = facets[0].facet_id
    decisions = []
    buckets = set()
    for evidence_id in claim.evidence_ids:
        matches = [
            decision
            for decision in getattr(source_filter, "decisions", ())
            if decision.facet_id == facet_id and decision.evidence_id == evidence_id
        ]
        if len(matches) != 1 or matches[0].eligible is not True:
            return "unknown", ()
        decision = matches[0]
        decisions.append(decision)
        buckets.add(_legal_effect_bucket(decision.legal_effect))
    if len(buckets) != 1 or "unknown" in buckets:
        return "unknown", tuple(decisions)
    return next(iter(buckets)), tuple(decisions)


def _document_sections(plan, accepted, by_index, groups, source_filter):
    claims_by_index = dict(zip(accepted.accepted_indices, accepted.claims, strict=True))
    atoms_by_id = {atom.id: atom for atom in plan.atoms if atom.kind == "facet"}
    groups_by_index: dict[int, list[Any]] = {}
    for group in groups:
        atom = atoms_by_id.get(group["atom_id"])
        if atom is None:
            continue
        for index in group["claim_indices"]:
            groups_by_index.setdefault(index, []).append(atom)
    sections = {key: [] for key in ("mandatory", "recommended", "official_scope", "unknown")}
    notes = {key: [] for key in sections}
    for index, line in by_index.items():
        claim = claims_by_index.get(index)
        atoms = groups_by_index.get(index, [])
        unique_atoms = {atom.id: atom for atom in atoms}
        if claim is None or len(unique_atoms) != 1:
            bucket, decisions = "unknown", ()
        else:
            bucket, decisions = _claim_document_bucket(
                source_filter,
                next(iter(unique_atoms.values())),
                claim,
            )
        sections[bucket].append(line)
        for decision in decisions:
            for condition in getattr(decision, "conditions", ()):
                note = "적용 범위: " + _safe(condition)
                if note not in notes[bucket]:
                    notes[bucket].append(note)
            for exclusion in getattr(decision, "exclusions", ()):
                note = "제외 범위: " + _safe(exclusion)
                if note not in notes[bucket]:
                    notes[bucket].append(note)
    return sections, notes


def _facet_gap_lines(plan, coverage_rows):
    """Render literal incomplete facets without depending on an R26 workflow."""
    atoms = getattr(plan, "atoms", None)
    if not atoms:
        return []
    by_requirement = {}
    duplicate_requirements = set()
    for row in coverage_rows or []:
        if not isinstance(row, dict):
            continue
        sid = row.get("requirement_id")
        if sid in by_requirement:
            duplicate_requirements.add(sid)
        else:
            by_requirement[sid] = row
    lines = []
    seen = set()
    for atom in atoms:
        if atom.kind != "facet":
            continue
        quote = _safe(atom.request_quote)
        if not quote:
            continue
        requirement = by_requirement.get(atom.subquestion_id)
        details = (
            requirement.get("r15_atoms", [])
            if requirement and atom.subquestion_id not in duplicate_requirements
            else []
        )
        matches = (
            [row for row in details if isinstance(row, dict) and row.get("atom_id") == atom.id]
            if isinstance(details, list)
            else []
        )
        detail = matches[0] if len(matches) == 1 else None
        status = (
            detail.get("status")
            if detail is not None
            and _safe(detail.get("request_quote")) == quote
            and detail.get("status") in {"complete", "partial", "unanswered"}
            else "unknown"
        )
        if status == "complete":
            continue
        key = atom.subquestion_id, atom.id, quote
        if key in seen:
            continue
        seen.add(key)
        if status == "partial":
            lines.append(
                f"부분 확인: “{quote}” — 관련 설명은 제공했지만 이 세부 요청 전체를 뒷받침하는 근거는 아직 부족합니다."
            )
        elif status == "unanswered":
            lines.append(f"미확인: “{quote}” — 승인된 근거가 없어 답변을 확정하지 않았습니다.")
        else:
            lines.append(
                f"미확인: “{quote}” — 세부 검증 결과가 누락되거나 요청과 일치하지 않아 충족 여부를 확인하지 못했습니다."
            )
    return lines


def _current_user_context(request, state) -> str:
    """Attribute current grounded user statements without asserting site facts."""
    quotes = []
    for fact in state.confirmed_facts:
        if fact.source == "user" and fact.turn == state.revision:
            clause = _grounded_clause(request.question, fact.quote)
            if clause and not _is_question(clause) and not _UNCERTAIN.search(clause):
                quotes.append(clause)
    for record in state.request_records:
        if record.status == "active" and record.turn == state.revision:
            clause = _grounded_clause(request.question, record.quote)
            if (
                clause
                and _COMMIT.search(clause)
                and not _is_question(clause)
                and not _UNCERTAIN.search(clause)
            ):
                quotes.append(clause)
    unique = list(dict.fromkeys(quotes))
    if not unique:
        return ""
    return (
        "말씀하신 이번 상담 전제: "
        + " / ".join(f"“{quote}”" for quote in unique[:3])
        + " (사용자 진술이며 현장 확인이나 시공 승인은 아닙니다.)"
    )


def _append_gaps(lines: list[str], plan, coverage_rows) -> None:
    gaps = _facet_gap_lines(plan, coverage_rows)
    if gaps:
        lines.append("아직 확인되지 않은 세부 항목")
        lines.extend(gaps)


def _append_common_notices(
    lines: list[str], request, plan, state, accepted, output, *, include_missing=True
) -> None:
    if any(r.status == "cancelled" and r.turn == state.revision for r in state.request_records):
        lines.insert(0, "말씀하신 작업 취소를 이번 상담 범위에 반영했어요.")
    if accepted.missing and include_missing:
        lines.append("일부 요청은 확인된 근거나 적용 조건이 부족해 답을 확정하지 못했어요.")
    if output.clarification:
        lines.append("추가로 확인할 사항: " + _safe(output.clarification))
    context = _current_user_context(request, state)
    if context:
        lines.append(context)
    lines.extend(validation.safety_notices(plan.risk_flags))


def _neutral_comparison_answer(request, plan, state, accepted, output, coverage_rows):
    """비교의 승인된 설명을 한 번씩 표시하고 실제 미충족 요청은 남긴다."""
    from .question_plan import neutral_comparison_alternatives

    alternatives = neutral_comparison_alternatives(plan)
    if not alternatives:
        return None
    by_index, citations_ok = _claim_lines(accepted, output.sources)
    if not citations_ok:
        return None
    groups = {g["atom_id"]: g for g in _facet_groups(plan, coverage_rows, by_index)}
    if set(groups) != {a.id for a in alternatives}:
        return None
    ordered = list(
        dict.fromkeys(
            index
            for atom in alternatives
            for index in groups[atom.id]["claim_indices"]
            if index in by_index
        )
    )
    if set(ordered) != set(by_index):
        return None
    lines = []
    if ordered:
        lines.append("비교에서 확인된 내용")
        lines.extend("- " + by_index[index] for index in ordered)
    if accepted.missing:
        incomplete = [
            _safe(atom.request_quote)
            for atom in alternatives
            if groups[atom.id]["status"] != "complete"
        ]
        if incomplete:
            lines.append("아직 충분히 확인하지 못한 비교 항목: " + ", ".join(incomplete) + ".")
        else:
            lines.append("각 대상의 설명은 확인했지만, 요청한 차이 전체는 아직 확인하지 못했어요.")
    _append_common_notices(lines, request, plan, state, accepted, output, include_missing=False)
    _record_display(output, accepted, lines, by_index)
    return "\n\n".join(dict.fromkeys(lines)) if lines else None


def _record_display(output, accepted, lines, by_index):
    """엔진이 조립한 표시 줄의 종류/주장 순서만 전달한다.

    완성 답변을 다시 분석하거나 근거 번호를 해석하지 않는다. 각
    표시 줄은 같은 조립 단계의 실제 검증 주장 ID로만 연결한다.
    """
    if not hasattr(output, "display_order"):
        return
    ordinal = {index: i for i, index in enumerate(accepted.accepted_indices)}
    claim_lines = {}
    for index, line in by_index.items():
        for prefix in ("", "- ", "  - "):
            claim_lines.setdefault(prefix + line, ordinal[index])
    notices = []
    order = []
    for line in lines:
        if not line:
            continue
        if line in claim_lines:
            ref = ("claim", claim_lines[line])
        else:
            if line not in notices:
                notices.append(line)
            ref = ("notice", notices.index(line))
        if ref not in order:
            order.append(ref)
    order.extend(("claim", i) for i in range(len(accepted.claims)) if ("claim", i) not in order)
    output.notices = notices
    output.display_order = order


def assemble(
    request, plan, state, accepted, output, coverage_rows, source_filter=None, final_use=None
) -> str:
    """Format accepted claims by intent while preserving citations and state.

    The function returns answer text only. It never changes claims, sources,
    coverage, trace, or the supplied consultation state.
    """
    if output.trace.api_failed:
        return output.answer
    if source_filter is not None and not r27_sources.is_verified_source_filter_result(
        source_filter
    ):
        raise TypeError("R27 answer assembly requires an issued, unchanged SourceFilterResult")
    if source_filter is not None:
        if final_use is None:
            raise TypeError("R27 answer assembly requires FinalUseResult")
        expected = final_use.accepted
        if getattr(final_use, "fatal", True) and expected.claims:
            raise TypeError("Fatal FinalUseResult cannot carry final claims")
        if list(getattr(accepted, "accepted_indices", ())) != list(expected.accepted_indices) or [
            claim.model_dump(mode="json") for claim in getattr(accepted, "claims", ())
        ] != [claim.model_dump(mode="json") for claim in expected.claims]:
            raise TypeError("R27 answer assembly received claims outside FinalUseResult")
        accepted = expected
        coverage_rows = final_use.coverage_rows
    elif final_use is None:
        # No R27 source/final-use proof means no raw accepted-claim rendering.
        if getattr(accepted, "claims", ()):
            return output.answer
    else:
        accepted = final_use.accepted
        coverage_rows = final_use.coverage_rows
    if final_use is not None and not final_use.fatal:
        comparison = _neutral_comparison_answer(
            request,
            plan,
            state,
            accepted,
            output,
            coverage_rows,
        )
        if comparison is not None:
            return comparison
    kind = _kind(request, plan, state)
    if kind is None:
        if final_use is not None and not final_use.fatal:
            gaps = _facet_gap_lines(plan, coverage_rows)
            if gaps:
                if hasattr(output, "display_order"):
                    for gap in gaps:
                        if gap not in output.notices:
                            output.notices.append(gap)
                            if output.display_order is not None:
                                output.display_order.append(("notice", len(output.notices) - 1))
                return output.answer + "\n\n" + "\n\n".join(gaps)
        return output.answer
    by_index, citations_ok = _claim_lines(accepted, output.sources)
    if not citations_ok:
        return output.answer
    groups = _facet_groups(plan, coverage_rows, by_index)
    lines: list[str] = []
    if kind == "moisture":
        observations = _moisture_observations(request, plan)
        if observations:
            lines.append("사용자 관찰 내용(원인 미확정)")
            lines.extend("- " + quote for quote in observations)
        if by_index:
            lines.append("확인된 근거")
            lines.extend("- " + line for line in by_index.values())
        else:
            lines.append("현재 확인된 근거만으로 젖음의 원인을 확정하지 않았습니다.")
        if accepted.missing and any(
            sub.intent == "method" and re.search(r"바로|즉시|해도\s*(?:되|괜찮)", sub.request_quote)
            for sub in plan.subquestions
        ):
            lines.append("현재 근거와 관찰만으로 바로 시공할 수 있는지는 확인되지 않았어요.")
    elif kind == "comparison":
        lines.append("비교 기준별 확인 내용")
        rendered = 0
        for group in groups:
            if group["lines"]:
                lines.append("- " + (group["quote"] or "확인된 비교 항목"))
                lines.extend("  - " + line for line in group["lines"])
                rendered += 1
        if rendered < 2:
            lines.append("근거가 확보된 비교 기준이 부족해 전체 우열은 판단하지 않았습니다.")
    elif kind == "documents":
        sections, notes = _document_sections(plan, accepted, by_index, groups, source_filter)
        labels = (
            (
                "mandatory",
                "법적 제출 의무로 확인된 자료 (법정 대상·의무 주체·제출 상대 범위에 한함)",
            ),
            ("recommended", "품질 확인을 위해 권장되는 자료 (법정 의무 아님)"),
            ("official_scope", "공식 기관 점검 범위 참고 (소비자 제출 의무 아님)"),
            ("unknown", "법적 분류가 확인되지 않은 자료 (필수 제출로 단정하지 않음)"),
        )
        for key, label in labels:
            if not sections[key]:
                continue
            lines.append(label)
            lines.extend("- " + claim for claim in sections[key])
            lines.extend("  - " + note for note in notes[key])
        lines.append("근거에 명시되지 않은 문서는 필수 제출자료로 분류하지 않았습니다.")
    else:
        lines.append("마감 전에 확인할 항목")
        if groups and any(group["lines"] for group in groups):
            for group in groups:
                if group["lines"]:
                    lines.append("- " + (group["quote"] or "확인 항목"))
                    lines.extend("  - " + claim for claim in group["lines"])
        else:
            lines.append("요청한 세부 항목을 뒷받침하는 근거가 아직 충분하지 않습니다.")
        lines.append("확인되지 않은 항목은 현장 확인 전 완료된 것으로 간주하지 않습니다.")
    _append_gaps(lines, plan, coverage_rows)
    _append_common_notices(lines, request, plan, state, accepted, output)
    lines = list(dict.fromkeys(line for line in lines if line))
    _record_display(output, accepted, lines, by_index)
    return "\n\n".join(lines) if lines else output.answer
