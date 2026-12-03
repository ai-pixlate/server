"""BE가 공급하는 고정 사전 실행 묶음과 content_type 대응표 [통합 D5 · D7 · D9-2 · 5.10 · 5.22].

- BE가 분석 실행 시작 시 DB 적재본으로 만든 묶음 하나를 실행 입력으로 받는다. AI는 실행 중 최신 DB나 다른 묶음을 읽지 않는다.
- AI는 원본 사전 ID(external_id)로 참조를 반환한다. DB PK 대응 · 당시 내용 고정은 BE 몫이다.
- 묶음 무결성: `bundle_sha256` = `bundle_sha256` 키를 뺀 묶음 객체의 JCS SHA-256(5.32와 같은 직렬화). 다르면 손상 — bundle_invalid.
- 개발용 필수값을 DB에서 얻지 못하면 AI가 만들지 않는다. 원래 없는 값(조문 · URL · 원본 판정값 · 확인일)은 null로 받는다.
- 대체 표현은 BE가 묶음 생성 시 배열로 변환해 준다. AI 실행 중에는 문자열을 나누지 않는다.
- 현지 사전 조회 실패는 `local=null` + `local_unavailable.reason`으로 받는다(D9-1: 검사 불가 안내 후 N3). 규제 묶음 실패는 BE의 N2 실패다.
- 개발용 예외 쌍(`overrides`)은 운영 규칙이 아니다(5.21 R04). 비어 있지 않으면 거부한다 — 조용히 무시하지 않는다.
- 채널 정책 행(판매 사이트를 고른 작업, PRD F-LOC-03)은 `channel`(고른 사이트의 행)로 받는다. 채널 사전 조회 실패는
  `channel_unavailable.reason`으로 받는다(제외 없이 검사 불가). 둘 다 없으면 채널 판정을 하지 않는 작업이며 기존 묶음과 같다.
  채널 부분의 필드 이름은 AI 제안이며 BE 확인 전이다(`open-questions.md` #102).
- OTC 종류 기준 공급(AI 합의 2026-12-02 · 사용자 전달, `contract.md` 9.1 · #47): BE가 공통 전체 + 고른 종류와 다른 cosmetic 행
  + 고른 종류의 otc 행을 골라 보내고, 묶음에 `regulation_scope`(basis=monograph · monograph_key)와 행별 `monograph_key`를 싣는다.
  그런 묶음에서는 공급된 행 전부가 검사 범위다 — 분류 필터(`applied_classes`)로 다시 거르지 않는다(`supplied_regulation`).
  종류 없는 묶음은 두 필드를 생략한다(null도 싣지 않음) — 기존 동작 · 직렬화 · 지문 그대로.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from pipeline.dictionary import JudgeDictView, JudgeItem, PolicyRules, VerdictRule
from pipeline.handoff.canonical import sha256_canonical, sha256_file
from pipeline.matching import PatternError, normalize_pattern

CONTENT_TYPES_PATH = Path(__file__).resolve().parents[1] / "data" / "content_types.json"
POLICY_RULES_PATH = Path(__file__).resolve().parents[1] / "data" / "policy_rules.json"  # 운영 정책 규칙(BE가 묶음 rules에 싣는다)
# 채널 대응표 · 채널 정책 규칙 행 — 별도 파일(A 결정 12-02). 채널 부분이 실린 묶음에만 쓰여 채널 없는 묶음 · 대응표 지문이 그대로다
CHANNEL_TYPES_PATH = Path(__file__).resolve().parents[1] / "data" / "content_types_channel.json"
CHANNEL_POLICY_RULES_PATH = Path(__file__).resolve().parents[1] / "data" / "policy_rules_channel.json"
SHA256 = r"^[0-9a-f]{64}$"


class BundleError(ValueError):
    """고정 묶음 · 대응표가 구조 · 무결성 · 지원 범위를 어긴다(bundle_invalid)."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceSnapshot(_Model):
    """근거 1건(expression_dictionary_evidence 1:N). 원래 없는 값은 null. 표시용 조문 · 링크는 대표 근거(is_primary)에서 고른다."""

    external_id: str | None = None
    source_type: str | None = None
    document: str | None = None
    quote: str | None = None
    article: str | None = None
    url: str | None = None
    is_primary: bool = Field(strict=True)


class RegulationRow(_Model):
    external_id: str = Field(min_length=1)
    regulatory_class: Literal["cosmetic", "otc", "common"]
    source_expression: str = Field(min_length=1)
    variant_ko: list[str] = Field(min_length=1)
    variant_en: list[str] = Field(default_factory=list)  # DB forbidden_en(영어 재대조 패턴). NULL이면 BE가 빈 목록으로 공급
    # 대체 표현: 배열 = BE가 구분 규칙(#71)에 따라 나눈 값 / 문자열 = 나누지 않은 원문(구분 규칙에 맞지 않는 값 — 규칙 적용 전에 고정된 묶음에만 남는다). 빈 문자열 · 빈 배열 = 없음.
    # AI는 문자열을 나누지 않는다. 원문 문자열은 정책의 "대체 표현 있음" 판단 · 스냅샷에만 쓰고 ⑧ 표현 지시로는 쓰지 않는다
    alternative_expression: list[str] | str = Field(default_factory=list)
    verdict_status: Literal["allowed", "conditional", "regulated"]  # DB 서비스 판정값. 시트의 rewritable은 regulated + 원값으로 온다
    source_verdict_status: str | None = None  # 원본 판정값(rewritable 등). 없으면 null(서비스 값으로 역추정하지 않음)
    reason: str = Field(min_length=1)
    evidence: list[EvidenceSnapshot] = Field(default_factory=list)
    confirmed_date: str | None = None
    # OTC 종류 열쇠(사전 행 monograph_key). 종류 기준 묶음(regulation_scope)에서만 온다 — common 행은 null.
    # 값이 없으면 직렬화(스냅샷)에서 빼서 종류 없는 묶음의 출력을 바꾸지 않는다
    monograph_key: str | None = Field(default=None, min_length=1, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _alternative_rule(self) -> "RegulationRow":
        if self.verdict_status == "allowed" and self.has_alternative:
            raise ValueError(f"{self.external_id}: allowed는 대체 표현이 없어야 한다")
        if sum(1 for e in self.evidence if e.is_primary) > 1:
            raise ValueError(f"{self.external_id}: 대표 근거(is_primary)가 둘 이상이다")
        return self

    @property
    def has_alternative(self) -> bool:
        a = self.alternative_expression
        return bool(a.strip()) if isinstance(a, str) else any(x.strip() for x in a)

    @property
    def alternatives_split(self) -> list[str] | None:
        """구분 규칙에 따라 나뉜 대체 표현. 나누지 않은 원문(문자열)이면 None — ⑧ 지시에 쓰지 않는다."""
        return list(self.alternative_expression) if isinstance(self.alternative_expression, list) else None

    @property
    def primary_evidence(self) -> EvidenceSnapshot | None:
        return next((e for e in self.evidence if e.is_primary), None)


class LocalRow(_Model):
    external_id: str = Field(min_length=1)
    item: str = Field(min_length=1)  # 항목명(content_type 코드가 아니다)
    patterns: list[str] = Field(min_length=1)
    verdict_status: Literal["irrelevant", "needs_fix"]
    exclusion_context: str = Field(min_length=1)
    keep_context: str = Field(min_length=1)
    seller_message: str = Field(min_length=1)
    confirmed_date: str | None = None


class RegulationPart(_Model):
    version: str = Field(min_length=1)
    entries: list[RegulationRow]


class LocalPart(_Model):
    version: str = Field(min_length=1)
    entries: list[LocalRow]


class LocalUnavailable(_Model):
    reason: str = Field(min_length=1)


class ChannelRow(_Model):
    """채널 정책 행 1건(dict_type=channel). 모양은 현지 행과 같고 판정값은 policy 하나다.
    규정 원문 · 근거(조문 식별자 · 링크)는 받지 않는다 — AI 판정에 쓰지 않으며 표시용 근거는 BE가 고정 묶음에서 찾는다."""

    external_id: str = Field(min_length=1)
    item: str = Field(min_length=1)  # 항목명(content_type 코드가 아니다)
    patterns: list[str] = Field(min_length=1)
    verdict_status: Literal["policy"]
    exclusion_context: str = Field(min_length=1)
    keep_context: str = Field(min_length=1)
    seller_message: str = Field(min_length=1)
    confirmed_date: str | None = None


class ChannelPart(_Model):
    site_key: str = Field(min_length=1)  # 작업에서 고른 판매 사이트. 행은 그 사이트의 것만 온다(선별은 BE)
    version: str = Field(min_length=1)
    entries: list[ChannelRow] = Field(min_length=1)  # 판정할 행이 없으면 channel을 보내지 않는다(빈 목록으로 완료 처리하지 않음)


class ChannelUnavailable(_Model):
    reason: str = Field(min_length=1)


class RegulationScope(_Model):
    """OTC 종류 기준 공급 표시. 있으면 regulation 의 행 전부가 이 작업의 규제 검사 범위다(선별은 BE)."""

    basis: Literal["monograph"]
    monograph_key: str = Field(min_length=1)


class RuntimeBundle(_Model):
    bundle_id: str = Field(min_length=1)
    bundle_sha256: str = Field(pattern=SHA256)
    target_country: str = Field(min_length=1)
    regulation_scope: RegulationScope | None = Field(default=None, exclude_if=lambda v: v is None)  # 종류 기준 묶음만
    regulation: RegulationPart
    local: LocalPart | None
    local_unavailable: LocalUnavailable | None = None
    channel: ChannelPart | None = None  # 판매 사이트를 고른 작업만. 없으면 채널 판정을 하지 않는다
    channel_unavailable: ChannelUnavailable | None = None  # 고른 사이트의 채널 사전 조회 실패(제외 없이 검사 불가)
    rules: dict[str, Any]  # PolicyRules 구조(rules_version · regulatory_class_map · verdict_map · uncertain_bucket · overrides)

    @model_validator(mode="after")
    def _local_xor(self) -> "RuntimeBundle":
        if (self.local is None) == (self.local_unavailable is None):
            raise ValueError("local과 local_unavailable 중 정확히 하나만 있어야 한다(현지 조회 실패면 local=null + 사유)")
        if self.channel is not None and self.channel_unavailable is not None:
            raise ValueError("channel과 channel_unavailable을 함께 보낼 수 없다(채널 조회 실패면 channel 없이 사유만)")
        return self

    @model_validator(mode="after")
    def _monograph_scope(self) -> "RuntimeBundle":
        """종류 기준 묶음의 행이 공급 규칙(공통 전체 + 다른 종류 cosmetic + 같은 종류 otc)과 맞는지. 종류 없는 묶음은 행에 열쇠가 없어야 한다."""
        entries = self.regulation.entries
        if self.regulation_scope is None:
            keyed = [e.external_id for e in entries if e.monograph_key is not None]
            if keyed:
                raise ValueError(f"regulation_scope 없는 묶음의 행에 monograph_key가 있다 {keyed}")
            return self
        k = self.regulation_scope.monograph_key
        bad = [e.external_id for e in entries
               if (e.regulatory_class == "common" and e.monograph_key is not None)
               or (e.regulatory_class == "otc" and e.monograph_key != k)
               or (e.regulatory_class == "cosmetic" and (e.monograph_key is None or e.monograph_key == k))]
        if bad:
            raise ValueError(f"종류 기준({k}) 공급 규칙과 맞지 않는 행 {bad} — common=열쇠 없음 · cosmetic=다른 종류 · otc=같은 종류")
        return self


@dataclass(frozen=True)
class LocalType:
    content_type: str
    external_id: str
    price_suffix_exception: bool


@dataclass(frozen=True)
class TypeMap:
    version: str
    sha256: str
    local: tuple[LocalType, ...]
    regulatory_content_type: str
    channel: tuple[LocalType, ...] = ()  # 채널 항목 대응(같은 모양). 채널 대응표가 없으면 빈 목록 — 채널 행을 받지 않는다
    # 채널 대응표 별도 파일의 판 · 지문(BE 연결 · A 결정 12-02). 본 대응표 지문(sha256)과 섞지 않아 채널 없는 실행의 지문이 그대로다
    channel_version: str | None = None
    channel_sha256: str | None = None

    def local_by_id(self) -> dict[str, LocalType]:
        return {t.external_id: t for t in self.local}


def _type_rows(raw: dict[str, Any], key: str) -> tuple[LocalType, ...]:
    return tuple(LocalType(x["content_type"], x["external_id"], bool(x.get("price_suffix_exception", False))) for x in raw.get(key, []))


def load_type_map(path: Path = CONTENT_TYPES_PATH, channel_path: Path | None = CHANNEL_TYPES_PATH) -> TypeMap:
    """본 대응표(현지 · 규제) + 채널 대응표(별도 파일 · 있으면). 본 파일의 판 · 지문은 채널 대응표와 무관하게 본 파일 바이트로만 정한다."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    local, channel = _type_rows(raw, "local"), _type_rows(raw, "channel")
    ch_version: str | None = None
    ch_sha: str | None = None
    if channel_path is not None and channel_path.exists():
        if channel:
            raise BundleError(f"채널 대응표가 {path.name} 와 {channel_path.name} 에 함께 있다 — 한 곳에만 둔다")
        craw = json.loads(channel_path.read_text(encoding="utf-8"))
        channel, ch_version, ch_sha = _type_rows(craw, "channel"), craw["version"], sha256_file(channel_path)
    types = [t.content_type for t in local + channel] + [raw["regulatory"]["content_type"]]
    if len(set(types)) != len(types) or len({t.external_id for t in local + channel}) != len(local + channel):
        raise BundleError(f"{path.name}: content_type 또는 external_id가 중복이다")
    return TypeMap(raw["version"], sha256_file(path), local, raw["regulatory"]["content_type"], channel, ch_version, ch_sha)


@dataclass(frozen=True)
class CheckedBundle:
    raw: RuntimeBundle
    rules: PolicyRules
    regulation: dict[str, RegulationRow]
    local: dict[str, LocalRow] | None
    types: TypeMap
    channel: dict[str, ChannelRow] | None = None

    @property
    def identity(self) -> dict[str, Any]:
        out = {"bundle_id": self.raw.bundle_id, "bundle_sha256": self.raw.bundle_sha256,
               "regulation_version": self.raw.regulation.version,
               "local_version": self.raw.local.version if self.raw.local else None,
               "rules_version": self.rules.rules_version, "rules_sha256": sha256_canonical(self.raw.rules),
               "type_map_version": self.types.version, "type_map_sha256": self.types.sha256}
        if self.raw.channel is not None:  # 채널이 없는 묶음의 식별 정보(입력 지문)는 그대로 둔다
            out["channel_site_key"] = self.raw.channel.site_key
            out["channel_version"] = self.raw.channel.version
            if self.types.channel_sha256 is not None:  # 채널 대응표 별도 파일을 쓴 경우만(합성 대응표 시험은 키를 더하지 않는다)
                out["channel_type_map_version"] = self.types.channel_version
                out["channel_type_map_sha256"] = self.types.channel_sha256
        if self.raw.regulation_scope is not None:  # 종류 없는 묶음의 식별 정보는 그대로 둔다(채널과 같은 방식)
            out["regulation_monograph_key"] = self.raw.regulation_scope.monograph_key
        return out

    @property
    def regulation_scope(self) -> dict[str, Any] | None:
        """종류 기준 공급 표시(JSON). 종류 없는 묶음은 None — 보고 · 지문에 키를 더하지 않는다."""
        s = self.raw.regulation_scope
        return None if s is None else {"basis": s.basis, "monograph_key": s.monograph_key}

    def supplied_regulation(self, regulatory_class: str) -> list[RegulationRow]:
        """이 작업의 규제 검사 범위(묶음 순서). 종류 기준 묶음은 공급된 행 전부(BE 선별 — 다시 거르지 않는다),
        종류 없는 묶음은 지금처럼 분류 규칙의 applied_classes 로 거른다. 판정 · 규칙 검사 · 번역 검토 · 검증기가 모두 이것을 쓴다."""
        applied = self.applied_classes(regulatory_class)
        if self.raw.regulation_scope is None:
            return [r for r in self.regulation.values() if r.regulatory_class in applied]
        if "otc" not in applied:
            raise BundleError(f"종류 기준 묶음(regulation_scope)은 OTC 기준 분류에서만 쓴다 — 요청 분류 {regulatory_class} · 적용 분류 {applied}")
        return list(self.regulation.values())

    @property
    def channel_requested(self) -> bool:
        """이 작업이 채널 판정 대상인지 — 채널 행을 받았거나 채널 사전 조회 실패를 받았다."""
        return self.raw.channel is not None or self.raw.channel_unavailable is not None

    def channel_types(self) -> tuple[LocalType, ...]:
        """받은 채널 행의 대응(대응표 순서). 고른 사이트의 행만 오므로 대응표의 일부일 수 있다."""
        return tuple(t for t in self.types.channel if self.channel is not None and t.external_id in self.channel)

    def applied_classes(self, regulatory_class: str) -> list[str]:
        return list(self.rules.regulatory_class_map[regulatory_class].applied_classes)

    def local_view(self) -> JudgeDictView:
        """③-1 맥락 판정용 뷰 — 정책 필드 없음(판정값 · 셀러 문장 · 대체 표현을 모델에 보내지 않는다). 대응표 순서."""
        assert self.local is not None
        items = tuple(JudgeItem(t.external_id, "local", self.local[t.external_id].item, tuple(self.local[t.external_id].patterns),
                                self.local[t.external_id].exclusion_context, self.local[t.external_id].keep_context)
                      for t in self.types.local)
        return JudgeDictView(items, {"local": self.raw.local.version}, {"bundle_sha256": self.raw.bundle_sha256})

    def channel_view(self) -> JudgeDictView:
        """채널 맥락 판정용 뷰 — 현지와 같이 항목명 · 패턴 · 맥락 두 열만(판정값 · 셀러 문장을 모델에 보내지 않는다). 대응표 순서."""
        assert self.channel is not None and self.raw.channel is not None
        items = tuple(JudgeItem(t.external_id, "channel", self.channel[t.external_id].item, tuple(self.channel[t.external_id].patterns),
                                self.channel[t.external_id].exclusion_context, self.channel[t.external_id].keep_context)
                      for t in self.channel_types())
        return JudgeDictView(items, {"channel": self.raw.channel.version}, {"bundle_sha256": self.raw.bundle_sha256})


def load_policy_rules(path: Path = POLICY_RULES_PATH) -> dict[str, Any]:
    """저장소의 운영 정책 규칙 원본(JSON 객체). BE가 묶음 생성 시 그대로 `rules`에 싣는다."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    PolicyRules.model_validate(raw)
    return raw


def load_channel_policy_rules(path: Path = CHANNEL_POLICY_RULES_PATH) -> list[dict[str, Any]]:
    """채널 정책 규칙 행(별도 파일). BE 는 채널 행이 실린 묶음에만 `rules.verdict_map` 끝에 그대로 덧붙인다.
    모든 행이 dict_type=channel 이어야 한다 — 규제 · 현지 규칙을 이 파일로 바꾸지 않는다."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw["verdict_map"]
    for r in rows:
        VerdictRule.model_validate(r)
        if r["dict_type"] != "channel":
            raise BundleError(f"{path.name}: 채널 규칙 파일에 {r['dict_type']} 행이 있다")
    if not rows:
        raise BundleError(f"{path.name}: 채널 규칙 행이 없다")
    return rows


def bundle_content_sha256(raw: dict[str, Any]) -> str:
    return sha256_canonical({k: v for k, v in raw.items() if k != "bundle_sha256"})


def check_bundle(raw: Any, *, target_country: str, types: TypeMap | None = None, regulatory_class: str | None = None) -> CheckedBundle:
    """구조 · 무결성 · 지원 범위를 검사한다. 어기면 BundleError. 최신 DB와 대조하지 않는다(D5).
    regulatory_class 를 주면 종류 기준 묶음(regulation_scope)이 그 분류에 쓸 수 있는지도 본다(OTC 기준 분류만)."""
    if not isinstance(raw, dict):
        raise BundleError("사전 묶음은 JSON 객체여야 한다")
    try:
        b = RuntimeBundle.model_validate(raw)
    except ValidationError as e:
        raise BundleError(f"사전 묶음 구조 오류: {e}") from e
    actual = bundle_content_sha256(raw)
    if actual != b.bundle_sha256:
        raise BundleError(f"사전 묶음 지문 불일치(손상 · 변경): 선언 {b.bundle_sha256[:12]}… · 계산 {actual[:12]}…")
    if b.target_country != target_country:
        raise BundleError(f"사전 묶음 국가 {b.target_country} ≠ 실행 국가 {target_country}")
    try:
        rules = PolicyRules.model_validate(b.rules)
    except ValidationError as e:
        raise BundleError(f"정책 규칙 구조 오류: {e}") from e
    if rules.overrides:
        raise BundleError("정책 규칙의 overrides(개발용 예외 쌍)는 운영 규칙이 아니다 — 5.23 감싸기 규칙으로 처리한다")
    types = types or load_type_map()
    problems: list[str] = []
    reg_ids = [e.external_id for e in b.regulation.entries]
    loc_ids = [e.external_id for e in b.local.entries] if b.local else []
    ch_ids = [e.external_id for e in b.channel.entries] if b.channel else []
    all_ids = reg_ids + loc_ids + ch_ids
    dup = sorted({i for i in all_ids if all_ids.count(i) > 1})
    if dup:
        problems.append(f"중복 external_id {dup}")
    if b.local is not None:
        want = {t.external_id for t in types.local}
        if set(loc_ids) != want:
            problems.append(f"현지 항목 {sorted(set(loc_ids))} ≠ 대응표 {sorted(want)} (미지원 항목은 공급 전에 거부)")
    if b.channel is not None:
        unknown = sorted(set(ch_ids) - {t.external_id for t in types.channel})
        if unknown:  # 고른 사이트의 행만 오므로 대응표의 일부여도 된다. 대응표에 없는 항목은 판정 대상 코드가 없어 받지 않는다
            problems.append(f"채널 항목 {unknown}이 대응표에 없다(미지원 항목은 공급 전에 거부)")
    # 정규화 후 빈 패턴 · 같은 문자열의 금지/허용 적재(D8: 적재 거부 대상)
    for lang, rows in (("ko", [(e, e.variant_ko) for e in b.regulation.entries]), ("en", [(e, e.variant_en) for e in b.regulation.entries])):
        seen: dict[str, tuple[str, bool]] = {}
        for e, pats in rows:
            for p in pats:
                try:
                    n = normalize_pattern(p, lang)  # type: ignore[arg-type]
                except PatternError as pe:
                    problems.append(f"{e.external_id} {lang}: {pe}")
                    continue
                allowed = e.verdict_status == "allowed"
                prev = seen.get(n)
                if prev is not None and prev[1] != allowed:
                    problems.append(f"{lang} 정규화 결과가 같은 금지/허용 패턴: {prev[0]} · {e.external_id} ({p!r})")
                seen.setdefault(n, (e.external_id, allowed))
    for e in (b.local.entries if b.local is not None else []) + (b.channel.entries if b.channel is not None else []):
        for p in e.patterns:
            try:
                normalize_pattern(p, "ko")
            except PatternError as pe:
                problems.append(f"{e.external_id}: {pe}")
    if problems:
        raise BundleError("사전 묶음 검증 실패: " + "; ".join(problems))
    cb = CheckedBundle(b, rules, {e.external_id: e for e in b.regulation.entries},
                       {e.external_id: e for e in b.local.entries} if b.local else None, types,
                       {e.external_id: e for e in b.channel.entries} if b.channel else None)
    if regulatory_class is not None and regulatory_class in rules.regulatory_class_map:
        cb.supplied_regulation(regulatory_class)  # 종류 기준 묶음 × OTC 기준이 아닌 분류면 BundleError
    return cb
