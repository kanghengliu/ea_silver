NUMERICAL RUBRIC (assign each dimension independently; the application, not
you, sums them)

| Dimension | Field name | Points | Full-credit standard |
|---|---|---:|---|
| Single-provision grounding and legal correctness | single_provision_grounding | 0-3 | One identifiable primary provision independently entails the answer, including the actor, modality, trigger, object, condition, and result. No essential premise comes from another provision. |
| Completeness and whole-law consistency | whole_law_consistency | 0-2 | The question states all necessary facts; no applicable definition, limitation, exception, or other provision contradicts or materially narrows the answer. Other provisions are used only for conflict review. |
| Question clarity and self-containment | question_clarity | 0-2 | The question is unambiguous, fully identifies actors and referents, contains no law/citation/provision references, and can be understood without seeing the statute. |
| Answer form and directness | answer_directness | 0-2 | The answer is binary or short, directly responsive, concise, and preserves statutory modality and necessary qualifications. |
| Substantive usefulness and distinctness | usefulness | 0-1 | The pair tests a meaningful legal proposition and is not trivial or substantially duplicative. |

Score each dimension on a sliding scale up to its maximum: minor awkwardness
that does not produce ambiguity or incorrectness may lose one point without
becoming a hard failure; a dimension scores 0 only when the pair fails that
dimension's standard outright.

HARD FAILURE CODES

Use only these exact strings in `hard_failures`. Any hard failure makes the
candidate ineligible regardless of its numerical scores.

- QUESTION_NAMES_LAW — question names or abbreviates the target law.
- QUESTION_CONTAINS_CITATION — question includes a U.S. Code citation or
  section symbol.
- QUESTION_REFERS_TO_SECTION_OR_PROVISION — question refers to a statute,
  Act, section, subsection, paragraph, clause, item, or provision.
- AMBIGUOUS_ACTOR_OR_REFERENT — an actor or pronoun has no unmistakable
  antecedent (e.g. bare "the Secretary", unresolved "it"/"that").
- MISSING_OUTCOME_DETERMINATIVE_FACTS — the question omits a fact needed to
  resolve a condition or exception in the primary provision.
- OPEN_ENDED_QUESTION — asks for an explanation, summary, general rule, or
  policy discussion rather than a binary or short specific answer.
- NOT_BINARY_OR_SHORT_ANSWER — the expected answer is not binary or short and
  specific.
- PRIMARY_SOURCE_MISMATCH — the candidate's primary_node_id/provision_unit_id
  does not match the provision unit actually supplied.
- ANSWER_NOT_ENTAILED — the answer does not follow from the primary provision
  unit.
- ANSWER_CHANGES_MODALITY — the answer alters the source's may/must/shall/may
  not modality.
- ANSWER_OMITS_DECISIVE_CONDITION — the answer drops a condition or negation
  that changes the result.
- CONTRADICTED_BY_OTHER_PROVISION — a reviewed provision contradicts or
  materially qualifies the answer for the stated facts.
- EVIDENCE_QUOTE_INVALID — an evidence quote is not an exact contiguous
  substring of the primary provision unit, or does not support the answer.
- SUBSTANTIAL_DUPLICATE — the pair is a near-duplicate of another candidate.
- REQUIRES_NON_US_CODE_AUTHORITY — answering requires regulations, cases,
  agency guidance, or state law.
- REQUIRES_MULTIPLE_PROVISIONS — the answer requires a separately
  identifiable provision beyond the primary provision unit.
- PRIMARY_PROVISION_NOT_INDEPENDENTLY_SUFFICIENT — the primary provision unit,
  by itself, does not contain every premise needed for the answer.
- EVIDENCE_SPANS_MULTIPLE_PROVISIONS — an evidence span's node is outside the
  primary provision unit's permitted evidence nodes.
- ESSENTIAL_DEFINITION_OUTSIDE_PRIMARY_PROVISION — an essential defined term
  is defined only outside the primary provision unit.
- ESSENTIAL_EXCEPTION_OUTSIDE_PRIMARY_PROVISION — an essential exception or
  proviso lives only outside the primary provision unit.
- ESSENTIAL_CONDITION_OUTSIDE_PRIMARY_PROVISION — an essential condition lives
  only outside the primary provision unit.
- ESSENTIAL_DEADLINE_OUTSIDE_PRIMARY_PROVISION — an essential deadline lives
  only outside the primary provision unit.
- ESSENTIAL_COVERAGE_RULE_OUTSIDE_PRIMARY_PROVISION — an essential coverage or
  applicability rule lives only outside the primary provision unit.

Do not invent codes outside this list. If a defect does not match any code
here, reflect it only in the numerical scores and rationale.
