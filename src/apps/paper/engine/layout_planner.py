from __future__ import annotations

from ..core.models import DocumentData, FormatConfig, LayoutPlan, LayoutStep
from ..infra.logging_utils import log_event


def plan_layout(doc: DocumentData, config: FormatConfig) -> LayoutPlan:
    log_event("plan_layout.start", paragraph_count=len(doc.paragraphs), flow_rule_count=len(config.flow_rules))
    steps = [
        LayoutStep(
            module=rule.module,
            start_node=rule.start_node,
            break_action=rule.break_action,
            page_number_rule=rule.page_number_rule,
            header_rule=rule.header_rule,
            alternate_start_nodes=rule.alternate_start_nodes,
        )
        for rule in config.flow_rules
    ]
    plan = LayoutPlan(steps=steps)
    for step in plan.steps:
        log_event(
            "plan_layout.step",
            module=step.module,
            start_node=step.start_node,
            break_action=step.break_action.value,
            page_number_rule=step.page_number_rule,
            header_rule=step.header_rule,
            alternate_start_nodes=step.alternate_start_nodes,
        )
    log_event("plan_layout.done", layout_steps=len(plan.steps))
    return plan
