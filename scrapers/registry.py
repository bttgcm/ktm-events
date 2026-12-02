"""Maps source names (from sources.yaml) to adapter classes.

To add a new source: write an adapter module implementing
EventSourceAdapter, add it here, then enable it in sources.yaml.
"""

from .alliance_francaise import AllianceFrancaiseAdapter
from .base import EventSourceAdapter
from .gallery_mcube import GalleryMcubeAdapter
from .kathmandu_institute import KathmanduInstituteAdapter
from .katajaam import KataJaamAdapter
from .mandala_theatre import MandalaTheatreAdapter
from .martin_chautari import MartinChautariAdapter
from .nepal_art_council import NepalArtCouncilAdapter
from .nepali_cinematheque import NepaliCinemathequeAdapter
from .photo_circle import PhotoCircleAdapter
from .sihp import SihpAdapter
from .spotted_by_sattya import SpottedBySattyaAdapter
from .suggested_events import SuggestedEventsAdapter
from .taragaon_next import TaragaonNextAdapter

ADAPTERS: dict[str, type[EventSourceAdapter]] = {
    "alliance_francaise": AllianceFrancaiseAdapter,
    "martin_chautari": MartinChautariAdapter,
    "taragaon_next": TaragaonNextAdapter,
    "mandala_theatre": MandalaTheatreAdapter,
    "katajaam": KataJaamAdapter,
    "nepal_art_council": NepalArtCouncilAdapter,
    "nepali_cinematheque": NepaliCinemathequeAdapter,
    "spotted_by_sattya": SpottedBySattyaAdapter,
    "sihp": SihpAdapter,
    "kathmandu_institute": KathmanduInstituteAdapter,
    "photo_circle": PhotoCircleAdapter,
    "gallery_mcube": GalleryMcubeAdapter,
    "suggested_events": SuggestedEventsAdapter,
}
