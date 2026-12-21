"""D-303. Правила завершения шагов сделки для всех представлений и команды done."""
DECISION_BLOCKS = frozenset({"tech_reply", "tech_register", "visa", "pricing", "negotiation_review", "catalog_approve"})


def requires_decision(block: str) -> bool:
    return block.partition(":")[0] in DECISION_BLOCKS
