"""R15 비용 제어. 단순 질의와 검증 가능한 회복만 호출한다."""

from __future__ import annotations

import json
import re

from . import generation, understanding
from .schemas import ConsultInput, GenerationDraft, QuestionPlan
from .state import user_subjects

_SIMPLE = re.compile(
    r"(?:뜻|정의|의미|무엇|뭐(?:예요|에요|죠|인가요|야)|"
    r"(?:재질|재료|소재)(?:은|는|이|가|로)?\s*(?:어떤|무엇|뭐))"
)
_COMPLEX = re.compile(
    r"\d|[·,/;:\n]|그리고|또한|동시|비교|장단점|각각|말고|대신|취소|"
    r"정정|교체|설치|철거|공사|시공|보수|수리|견적|가격|비용|기간|"
    r"안전|하중|습기|젖|조건|때문|만약|경우|가능|적합|(?:할|하)지\s*|"
    r"포켓|단\s*내림|설비|구조|내력|방화|내화|스프링클러|전기|배선|배관|"
    r"아까|앞서|그러면|그럼|기존|새로|(?:라|이|하|되)면|"
    r"어떻|왜|어디|얼마|몇|해야|먼저|후에|전에|만으로|만\s*"
)
_STATUS = {"unanswered": 0, "partial": 1, "complete": 2}


def simple_analysis_free(request: ConsultInput, scoped: ConsultInput, base: QuestionPlan) -> bool:
    """새 대화의 명백한 한 가지 정의/재료 질문만 분석 호출 생략."""
    q = request.question.strip()
    return bool(
        q == scoped.question.strip()
        and len(q) <= 80
        and q.count("?") + q.count("？") <= 1
        and not any(c in q.rstrip("?？") for c in ".!?。？")
        and _SIMPLE.search(q)
        and not _COMPLEX.search(q)
        and not request.history
        and not request.readonly_facts
        and request.state.revision == 0
        and not any(
            (
                request.state.current_subjects,
                request.state.confirmed_facts,
                request.state.constraints,
                request.state.preferences,
                request.state.assumptions,
                request.state.unresolved,
                request.state.pending_question,
                request.state.active_subquestions,
                request.state.relevant_evidence_ids,
                request.state.request_records,
            )
        )
        and not base.risk_flags
        and len(base.subquestions) == 1
        and len(set(user_subjects(q))) == 1
        and base.operation in {"meaning", "material"}
        and set(base.intents) <= {"meaning", "material"}
        and not understanding.needs_analysis(request, base)
    )


def has_reviewable_claim(draft: GenerationDraft) -> bool:
    return any(
        c.status in {"answered", "conditional"} and c.text.strip() and c.evidence_ids
        for c in draft.claims
    )


def repair_messages(messages, rows, targets):
    """원자 누락 요약만 모델 데이터로 전달한다. 검토자의 자유 지시를 재사용하지 않는다."""
    data = json.loads(messages[1][1])
    missing = []
    for row in rows:
        if row["requirement_id"] not in targets:
            continue
        for atom in row.get("r15_atoms", []):
            details = [
                {
                    "kind": d.get("kind"),
                    "status": d.get("status"),
                    "reason_codes": d.get("reason_codes", []),
                }
                for d in atom.get("important_details", [])
                if d.get("status") != "complete"
            ]
            if atom.get("status") != "complete" or details:
                missing.append(
                    {
                        "requirement_id": row["requirement_id"],
                        "atom_id": atom["atom_id"],
                        "kind": atom["kind"],
                        "request_quote": atom["request_quote"],
                        "status": atom["status"],
                        "important_details": details,
                    }
                )
    data["missing_atoms"] = missing
    return [
        ("system", messages[0][1] + "\n\n" + generation.prompt("answer_r15")),
        ("user", json.dumps(generation._mask_data(data), ensure_ascii=False)),
    ]


def repair_progress(old, new, old_rows, new_rows, targets) -> bool:
    """원자 회복 없는 단순 점수 변동 또는 이미 확인된 세부 사항 손실은 거부."""
    if len(new.claims) <= len(old.claims):
        return False
    before = {
        a["atom_id"]: (row["requirement_id"], a)
        for row in old_rows
        for a in row.get("r15_atoms", [])
    }
    after = {
        a["atom_id"]: (row["requirement_id"], a)
        for row in new_rows
        for a in row.get("r15_atoms", [])
    }
    if not before or before.keys() != after.keys():
        return False
    improved = False
    # 결합 draft는 기존 승인 주장으로 시작하므로 신규 인덱스는 이 경계 이후다.
    new_indices = set(new.accepted_indices[len(old.claims) :])
    for aid, (sid, atom) in before.items():
        nsid, nxt = after[aid]
        if (
            sid != nsid
            or atom["kind"] != nxt["kind"]
            or atom["request_quote"] != nxt["request_quote"]
        ):
            return False
        old_status, new_status = _STATUS.get(atom["status"], -1), _STATUS.get(nxt["status"], -1)
        if old_status < 0 or new_status < old_status:
            return False
        linked = new_indices.intersection(nxt.get("accepted_claim_indices", []))
        if sid in targets and linked and new_status > old_status:
            improved = True
        old_details = {
            (d.get("kind"), d.get("evidence_id")): d for d in atom.get("important_details", [])
        }
        new_details = {
            (d.get("kind"), d.get("evidence_id")): d for d in nxt.get("important_details", [])
        }
        for key, detail in old_details.items():
            other = new_details.get(key)
            status = _STATUS.get(detail.get("status"), -1)
            if status < 0:
                return False
            if other is None:
                if status > 0:
                    return False
                continue
            next_status = _STATUS.get(other.get("status"), -1)
            if next_status < status:
                return False
            if (
                sid in targets
                and next_status > status
                and new_indices.intersection(other.get("accepted_claim_indices", []))
            ):
                improved = True
    return improved
