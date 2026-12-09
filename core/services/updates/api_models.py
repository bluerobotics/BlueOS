from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class GenerationInfo(BaseModel):
    generation: int = Field(..., description="Generation number from the system-<n>-link symlink")
    toplevel: str = Field(..., description="Store path of the system closure. Two builds of one version differ here.")
    version: str = Field(..., description="Version the generation reports")
    channel: str = Field(..., description="Release channel the generation was built for")
    revision: str = Field(..., description="Commit the generation was built from")
    created: datetime = Field(..., description="When the generation link was created")
    current: bool = Field(..., description="Whether this is what the system is running right now")
    known_good: bool = Field(..., description="Whether the rollback machinery recorded this generation as healthy")
    reboot_required: bool = Field(..., description="Whether booting this generation needs a reboot to take effect")


class PendingActivation(BaseModel):
    toplevel: str = Field(..., description="Store path the activation is switching to")
    mode: str = Field(..., description="`switch` applies the generation now; `boot` installs it for the next boot")


class StatusResponse(BaseModel):
    current: GenerationInfo = Field(..., description="The generation the system is running")
    known_good: Optional[GenerationInfo] = Field(
        None, description="The last generation that booted and passed its health check, what a rollback returns to"
    )
    installed: Optional[GenerationInfo] = Field(
        None, description="What the system profile points at, when that is not what is running"
    )
    pending: Optional[PendingActivation] = Field(
        None, description="An activation that has not confirmed itself yet, whose rollback timer is running"
    )
    reboot_required: bool = Field(..., description="Whether a reboot is what stands between `installed` and `current`")
    rolled_back_from: Optional[str] = Field(
        None, description="The generation that was running when an update failed and was rolled back"
    )
    last_switch_log: Optional[str] = Field(
        None, description="Output of the last activation's switch-to-configuration, which runs detached"
    )


class GenerationsResponse(BaseModel):
    generations: List[GenerationInfo] = Field(..., description="Every generation on the system profile, newest first")


class DeploymentResponse(BaseModel):
    generations: bool = Field(..., description="Whether this host keeps versions as NixOS generations")
    images: bool = Field(..., description="Whether BlueOS runs as a container whose image the version chooser owns")


class ActivationResponse(BaseModel):
    toplevel: str = Field(..., description="Store path of the generation the activation starts")
    reboot_required: bool = Field(..., description="Whether the generation only takes effect after a reboot")
    message: str = Field(..., description="Human readable account of what was started")
    log: str = Field(..., description="Where the detached switch writes its progress; read the outcome from /status")


class Release(BaseModel):
    board: str = Field(..., description="Board the build is published for")
    channel: str = Field("", description="Release channel the build belongs to")
    version: str = Field(..., description="Version the build reports")
    revision: str = Field("", description="Commit the build was made from")
    toplevel: str = Field(..., description="Store path the publisher put in the binary cache")
    published: Optional[datetime] = Field(None, description="When the build was published")


class ReleasesResponse(BaseModel):
    releases: List[Release] = Field(..., description="Published builds this vehicle can download, newest first")
    error: Optional[str] = Field(None, description="Why the list is empty, when it is empty because something failed")


class DownloadResponse(BaseModel):
    toplevel: str = Field(..., description="Store path that is now in the store")
    message: str = Field(..., description="Human readable account of what was downloaded")


class ToplevelRequest(BaseModel):
    toplevel: str = Field(..., description="Store path of a built system closure, as CI prints it")


class ErrorBody(BaseModel):
    message: str = Field(..., description="What went wrong")
