"""Vulture false positives: names used implicitly (TypedDict payload fields, pytest hooks/fixtures)."""
already_downloaded  # dataset download result
position_in_queue  # dataset result and panel card
file_count  # dataset view and panel card
deleted  # dataset deletion result
freed_bytes  # dataset deletion result
running_cell_id  # notebook panel state
pytest_collection_modifyitems  # unused function (tests/conftest.py:59)
config  # unused variable (tests/conftest.py:59)
empty_cache  # unused function (tests/datasets/test_dataset_search.py:11)
no_dns  # unused function (tests/datasets/test_dataset_service.py:31)
no_dns  # unused function (tests/datasets/test_dataset_sources.py:19)
pytestmark  # unused variable (tests/test_workspace_kernels.py:18)
missing_files  # dataset view
close_workspace_databases  # autouse pytest fixture (tests/conftest.py)
project_p  # pytest fixture, injected by parameter name (tests/test_workspace_service.py)
input_str  # LangChain callback argument of on_tool_start (sillytherin_agent/agent/tool_progress.py, sillytherin_observability/agent_observer.py)
no_network  # pytest fixture, injected by parameter name (tests/agent/test_plain_tools.py)
anas_lister  # pytest fixture, injected by parameter name (tests/api/test_kaggle_list_handler.py)
default  # parameter of the ProjectSession protocol, must match the real session (sillytherin_agent/features/projects/service.py)
