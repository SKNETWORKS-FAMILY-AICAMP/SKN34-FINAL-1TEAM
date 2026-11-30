"""R24 demand coverage hints, with the frozen R23 proposal/validation contract.

All tags are only lexical navigation aids over the already eligible source packet.
No new technical claim, source, condition, or approval is synthesized here.
"""

from __future__ import annotations

import json
import re

from . import generation, r23_generation

R23Draft = r23_generation.R23Draft
prepare_draft = r23_generation.prepare_draft

# General information dimensions, not case-specific answer templates.
_DIMENSIONS = {
    "mechanism": r"구조|원리|방식|작동|이동|경로|구성|지지|고정|하중|접합",
    "comparison": r"비교|차이|반면|별도|대신|유지|교체|대체|장점|단점",
    "measurement": r"실측|치수|규격|간격|여유|폭|높이|두께|깊이|길이|수평|수직",
    "interference": r"간섭|충돌|동선|개폐|공간|이격|배치|겹침",
    "cause": r"원인|발생|유입|열교|온도|습도|누수|결로|균열|변형|손상",
    "verification": r"점검|확인|검사|측정|조사|시험|판별|구분",
    "sequence": r"먼저|이후|이전|전후|순서|시공 전|보수|건조|마감|협의",
    "documentation": r"도면|시방|성적서|서류|문서|인정|증빙|품질관리|기준",
    "actor_scope": r"책임|의무|주체|제출|공급|관리|시공자|제조|검사기관|적용 대상",
    "estimate_scope": r"작업 범위|공사 범위|포함|제외|자재|인력|인건비|자재비|수량|견적",
    "limits": r"경우|조건|전제|적용|한정|제외|만으로|않|불가|보장|금지|안전",
}
_PATTERNS = {name: re.compile(pattern) for name, pattern in _DIMENSIONS.items()}
_INTENT = {
    "meaning": ("mechanism", "comparison", "limits"),
    "choose": ("mechanism", "comparison", "measurement", "interference", "limits"),
    "material": ("mechanism", "comparison", "measurement", "limits"),
    "method": ("mechanism", "measurement", "interference", "sequence", "verification", "limits"),
    "prep": ("measurement", "interference", "verification", "sequence", "documentation", "limits"),
    "order": ("sequence", "verification", "interference", "limits"),
    "defect": ("cause", "verification", "sequence", "limits"),
    "safety": ("mechanism", "verification", "documentation", "actor_scope", "limits"),
    "legal": ("documentation", "actor_scope", "verification", "limits"),
    "price": ("estimate_scope", "measurement", "limits"),
    "period": ("sequence", "estimate_scope", "limits"),
    "diy": ("mechanism", "sequence", "verification", "limits"),
}


def dimensions(text):
    return tuple(key for key, pat in _PATTERNS.items() if pat.search(text))


def coverage_hints(payload):
    """Group only packet-owned aliases, keeping literal quotes and uncertainty."""
    plan = payload.get("plan", {})
    atoms = plan.get("atoms", [])
    rows = payload.get("evidence", [])
    allowed = {
        r["requirement_id"]: set(r["allowed_evidence_ids"]) for r in payload.get("requirements", [])
    }
    result = []
    for sub in plan.get("subquestions", []):
        sid = sub["id"]
        quote = sub.get("request_quote", "")
        wanted = tuple(
            dict.fromkeys(
                [
                    *_INTENT.get(sub.get("intent"), ()),
                    *dimensions(quote),
                ]
            )
        )
        owned = [
            r
            for r in rows
            if r["evidence_id"] in allowed.get(sid, set()) and sid in r.get("subquestion_ids", [])
        ]
        tags = [(r["evidence_id"], set(dimensions(r["technical_body"]))) for r in owned]
        facets = [
            a["request_quote"]
            for a in atoms
            if a.get("subquestion_id") == sid and a.get("kind") == "facet"
        ]
        result.append(
            {
                "requirement_id": sid,
                "literal_facets": facets,
                "dimension_candidates": [
                    {
                        "dimension": dim,
                        "candidate_ids": [eid for eid, hints in tags if dim in hints],
                    }
                    for dim in wanted
                ],
            }
        )
    return result


def answer_messages(request, plan, state, matches):
    # Reuse R23's exact eligible whole-span packet and privacy filtering.
    # Work exclusively on its already masked user data.
    base = r23_generation.answer_messages(request, plan, state, matches)
    payload = json.loads(base[1][1])
    payload["coverage_hints"] = coverage_hints(payload)
    return generation.messages("answer_r24", payload)
