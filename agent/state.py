from langgraph.graph import MessagesState


class ReviewState(MessagesState):
    pr_url: str
    pr_data: dict
    findings: list[dict]
    score: int
    retry_count: int
    review_url: str
    dry_run: bool
    summary_comment: str
    recommendation: str   # "approve" | "request_changes" | "comment"
    post_status: dict     # raw result from post_summary_review, including _attempts log
