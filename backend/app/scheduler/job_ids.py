"""APScheduler job ids shared by the code that creates jobs and the code that removes them."""

HEADLESS_JOB_PREFIX = "headless_"


def headless_job_id(campaign_id) -> str:
    """Id of the scheduled headless-blog publish of one Campaign."""
    return f"{HEADLESS_JOB_PREFIX}{campaign_id}"
