from langgraph.graph import END, START, StateGraph

from agent.nodes import analyser, critic, ingestor, poster, summariser
from agent.state import ReviewState

# analyser may re-run up to MAX_RETRIES times when critic scores < 6
MAX_RETRIES = 2


def _route_critic(state: ReviewState) -> str:
    """Return 'analyser' to retry or 'summariser' to finalise."""
    if state.get("score", 10) < 6 and state.get("retry_count", 0) <= MAX_RETRIES:
        return "analyser"
    return "summariser"


def build_graph() -> StateGraph:
    graph = StateGraph(ReviewState)

    graph.add_node("ingestor", ingestor)
    graph.add_node("analyser", analyser)
    graph.add_node("critic", critic)
    graph.add_node("summariser", summariser)
    graph.add_node("poster", poster)

    graph.add_edge(START, "ingestor")
    graph.add_edge("ingestor", "analyser")
    graph.add_edge("analyser", "critic")
    graph.add_conditional_edges(
        "critic",
        _route_critic,
        {"analyser": "analyser", "summariser": "summariser"},
    )
    graph.add_edge("summariser", "poster")
    graph.add_edge("poster", END)

    return graph.compile()


app = build_graph()
