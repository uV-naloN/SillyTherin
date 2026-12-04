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
model_config  # Pydantic model settings, read by Pydantic
handle_validation_error  # LangChain BaseTool setting (sillytherin_agent/agent/tool_kit.py)
handle_tool_error  # LangChain BaseTool setting (sillytherin_agent/agent/tool_kit.py)
by_you  # chat.deleted payload field, read by the page
purpose  # ask.opened payload field, read by the page
is_naming  # chat summary payload field, read by the page
snippet  # SearchHit field, read by the model
run_inline  # LangChain callback handler setting (sillytherin_observability/agent_observer.py)
trust_env  # httpx client setting (sillytherin_observability/langfuse_worker.py)
_content_consumed  # requests.Response internal (sillytherin_observability/langfuse_worker.py)
on_tool_error  # LangChain callback hook
awrap_model_call  # LangChain agent middleware hook
aafter_model  # LangChain agent middleware hook
serialize_reply_content  # Pydantic @model_serializer
asset  # FastAPI route (sillytherin_agent/api/app.py)
pytest_plugins  # pytest plugin list (tests/conftest.py)
use_synthetic_api_key  # autouse pytest fixture
no_saved_keys  # autouse pytest fixture
no_saved_key  # autouse pytest fixture
return_value  # unittest.mock attribute
log_message  # http.server.BaseHTTPRequestHandler hook (tests/fakes/network.py)
do_GET  # http.server.BaseHTTPRequestHandler hook (tests/fakes/network.py)
do_POST  # http.server.BaseHTTPRequestHandler hook (tests/fakes/network.py)
_generate  # LangChain BaseChatModel hook (tests/fakes/scripted_chat_model.py)
_agenerate  # LangChain BaseChatModel hook (tests/fakes/scripted_chat_model.py)
_llm_type  # LangChain BaseChatModel hook (tests/fakes/scripted_chat_model.py)
