# SPDX-License-Identifier: MIT
"""Studio plugin SDK: the generation provider interface, its types, the plugin manifest and a test kit.

    from studio_plugin_sdk import Provider, GenRequest, Estimate, Handle, Status, Output, ProviderError
    from studio_plugin_sdk import PluginManifest, Setting
    from studio_plugin_sdk.testing import ContractTests, Case     # the conformance kit (pytest)

See docs/plugins/provider-guide.md in the Studio repository.
"""
from studio_plugin_sdk.contract import (  # noqa: F401
    FINAL_STATES, Account, CancelFn, Estimate, GenerationRequest, GenRequest, Handle, JobStatus, Kind, ModelSpec,
    Output, Provider, ProviderError, Quote, Reference, RunContext, State, Status, TestResult, supports_cancel)
from studio_plugin_sdk.manifest import ManifestProblem, PluginManifest, Setting, sdk_supported  # noqa: F401

__version__ = "1.0.0"
SDK_VERSION = __version__
ENTRY_POINT_GROUP = "studio.providers"
