from .ietf import IetfAdapter
from .pegel import PegelAdapter
from .releases import GithubReleaseAdapter, GoReleaseAdapter, NodeAdapter
from .wiki import WikiAdapter

ALL = [PegelAdapter, WikiAdapter, NodeAdapter, GithubReleaseAdapter, GoReleaseAdapter, IetfAdapter]
