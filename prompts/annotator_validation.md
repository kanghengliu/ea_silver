Q1 — Self-reference to the law
Does the question name or abbreviate the target law, include a citation or
section symbol (e.g., "§," "U.S.C."), or otherwise refer to a statute, Act,
section, subsection, paragraph, clause, item, or provision?
Codes: QUESTION_NAMES_LAW, QUESTION_CONTAINS_CITATION,
QUESTION_REFERS_TO_SECTION_OR_PROVISION

Q2 — Self-containment of the question
Read the question alone, without the statute. Does it fail to fully identify
itself — either because an actor or pronoun has no single unmistakable
antecedent, or because it omits a fact needed to know whether a condition or
exception applies?
Codes: AMBIGUOUS_ACTOR_OR_REFERENT, MISSING_OUTCOME_DETERMINATIVE_FACTS

Q3 — Answer format
Does the question call for a long explanation, summary, or general/policy
discussion, or otherwise fail to have a binary ("yes" vs. "no") or short, specific correct
answer?
Codes: OPEN_ENDED_QUESTION, NOT_BINARY_OR_SHORT_ANSWER

Q4 — Answer correctness against the primary provision
Given only the primary provision's text (and surrounding context), does the stated answer fail to follow directly from it — because
it isn't entailed, it drops a condition or negation that would change the
result, or another provision contradicts or materially narrows it for the
stated facts?
Codes: ANSWER_NOT_ENTAILED, ANSWER_OMITS_DECISIVE_CONDITION,
CONTRADICTED_BY_OTHER_PROVISION

Q5 — Independent sufficiency of the primary provision
Does answering the question require anything beyond the primary provision by
itself — non-U.S.-Code authority (regulation, case, agency guidance, state
law), a second identifiable Code provision, or an essential definition,
exception, condition, deadline, or coverage rule that lives only outside the
primary provision?
Codes: REQUIRES_NON_US_CODE_AUTHORITY, REQUIRES_MULTIPLE_PROVISIONS,
PRIMARY_PROVISION_NOT_INDEPENDENTLY_SUFFICIENT,
ESSENTIAL_DEFINITION_OUTSIDE_PRIMARY_PROVISION,
ESSENTIAL_EXCEPTION_OUTSIDE_PRIMARY_PROVISION,
ESSENTIAL_CONDITION_OUTSIDE_PRIMARY_PROVISION,
ESSENTIAL_DEADLINE_OUTSIDE_PRIMARY_PROVISION,
ESSENTIAL_COVERAGE_RULE_OUTSIDE_PRIMARY_PROVISION

