"""Director pipeline brains (plan.md sections 4 and 5).

A brain is one pipeline stage with an input, an output artifact and a quality gate. A brain is made of slots; each
slot has an ordered list of agents, and the first agent whose output passes the slot's validator wins.
Nothing in the existing director path imports this package yet, so current behaviour is unchanged.
"""
from pipeline.brains.core import (  # noqa: F401
    Agent, AgentError, Brain, JobContext, NeedsAttention, Slot, run_brain, run_slot,
)
