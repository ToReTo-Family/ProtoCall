class PipelineError(RuntimeError):
    """Failure with a named stage; the original exception remains as __cause__."""
    def __init__(self, stage: str, message: str):
        self.stage = stage
        super().__init__(f"{stage}: {message}")


class PipelineFormatError(PipelineError):
    """Invalid data at a model boundary, distinct from inference failures."""


class PipelineControlError(Exception):
    """Cancellation or worker ownership loss must cross model-stage boundaries."""
