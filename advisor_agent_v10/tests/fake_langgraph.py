"""Tiny stand-ins for langgraph / langchain_core, installed ONLY when the real packages are missing.
They mimic the semantics the advisor graph relies on: per-thread persisted state, dict updates overwrite keys,
`messages` appends, conditional edges, nodes that optionally take `config`."""
from __future__ import annotations

import inspect
import sys
import types


def install():
    try:
        import langgraph  # noqa: F401
        import langchain_core  # noqa: F401
        return False
    except ImportError:
        pass

    class _Msg:
        type = "base"

        def __init__(self, content=""):
            self.content = content

    class HumanMessage(_Msg):
        type = "human"

    class AIMessage(_Msg):
        type = "ai"

    class SystemMessage(_Msg):
        type = "system"

    lc = types.ModuleType("langchain_core")
    msgs = types.ModuleType("langchain_core.messages")
    run = types.ModuleType("langchain_core.runnables")
    msgs.AIMessage, msgs.HumanMessage, msgs.SystemMessage, msgs.AnyMessage = AIMessage, HumanMessage, SystemMessage, _Msg
    run.RunnableConfig = dict

    START, END = "__start__", "__end__"

    class MemorySaver:
        def __init__(self):
            self.threads = {}

    class StateGraph:
        def __init__(self, schema):
            self.nodes, self.edges, self.cond = {}, {}, {}

        def add_node(self, name, fn):
            self.nodes[name] = fn

        def add_edge(self, a, b):
            self.edges[a] = b

        def add_conditional_edges(self, src, fn, mapping):
            self.cond[src] = (fn, mapping)

        def compile(self, checkpointer=None):
            return _Compiled(self, checkpointer or MemorySaver())

    class _Compiled:
        def __init__(self, g, saver):
            self.g, self.saver = g, saver

        def invoke(self, inp, cfg):
            thread = cfg["configurable"]["thread_id"]
            state = self.saver.threads.setdefault(thread, {"messages": []})
            for m in inp.get("messages", []):
                state["messages"] = state["messages"] + [HumanMessage(m[1]) if isinstance(m, tuple) else m]
            node, steps = self.g.edges[START], 0
            while node != END:
                steps += 1
                assert steps < 60, "graph looped"
                fn = self.g.nodes[node]
                params = len(inspect.signature(fn).parameters)
                update = fn(state, cfg) if params > 1 else fn(state)
                for k, v in (update or {}).items():
                    state[k] = (state.get("messages", []) + list(v)) if k == "messages" else v
                if node in self.g.cond:
                    f, mapping = self.g.cond[node]
                    node = mapping[f(state)]
                else:
                    node = self.g.edges[node]
            return dict(state)

    lg, cp, mem, gr, gm = (types.ModuleType(n) for n in
                           ["langgraph", "langgraph.checkpoint", "langgraph.checkpoint.memory", "langgraph.graph", "langgraph.graph.message"])
    mem.MemorySaver = MemorySaver
    gr.END, gr.START, gr.StateGraph = END, START, StateGraph
    gm.add_messages = lambda a, b: a + b
    sys.modules.update({"langchain_core": lc, "langchain_core.messages": msgs, "langchain_core.runnables": run, "langgraph": lg,
                        "langgraph.checkpoint": cp, "langgraph.checkpoint.memory": mem, "langgraph.graph": gr,
                        "langgraph.graph.message": gm})
    return True
