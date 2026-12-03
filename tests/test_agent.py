from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.agent import SYSTEM_PROMPT, build_agent

TEST_DRAFT = """\
```python
from src.samples.sample2 import divide

def test_divide_returns_quotient():
    assert divide(6, 3) == 2
```
"""


class FakeToolModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


# Return a fake model with scripted messages that call the read_input tool and then return a test draft.
def _fake_model():
    return FakeToolModel(
        messages=iter([
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_input",
                        "args": {"path": "src/samples/sample2.py"},
                        "id": "call_1"
                    }
                ]
            ),
            AIMessage(content=TEST_DRAFT)
        ])
    )


def test_agent_calls_read_input_then_replies_with_tests():
    agent = build_agent(model=_fake_model())
    
    result = agent.invoke(
        {"messages": [HumanMessage(content="Write tests for divide in src/samples/sample2.py")]}
    )
    
    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert tool_messages[0].name == "read_input"
    assert "divide" in tool_messages[0].text
    assert "def test_" in result["messages"][-1].text


def test_system_prompt_requires_read_input_first():
    assert "call the `read_input` tool first" in SYSTEM_PROMPT


# The agent stops after 4 model calls, even if the model keeps asking for tools
def test_agent_stops_at_model_call_limit():
    tool_calls = [
        AIMessage(content="", tool_calls=[
            {"name": "read_input", "args": {"path": "src/samples/sample2.py"}, "id": f"call_{i}"}
        ])
        for i in range(10)
    ]
    agent = build_agent(model=FakeToolModel(messages=iter(tool_calls)))

    result = agent.invoke({"messages": [HumanMessage(content="Write tests")]})

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 6
    assert result["messages"][-1].text.startswith("Model call limits exceeded")


# The agent can run its draft; run_sandboxed is faked, so no container starts
def test_agent_runs_the_draft_with_run_tests(monkeypatch):
    modules = []

    def fake_run_sandboxed(source, test_code, module="my_module.py"):
        modules.append(module)
        return {"exit_code": 0, "passed": 1, "failed": 0, "errors": 0, "output": "1 passed in 0.01s"}

    monkeypatch.setattr("src.tools.run_tests.run_sandboxed", fake_run_sandboxed)
    model = FakeToolModel(messages=iter([
        AIMessage(content="", tool_calls=[
            {"name": "read_input", "args": {"path": "src/samples/sample2.py"}, "id": "call_1"}
        ]),
        AIMessage(content="", tool_calls=[{
            "name": "run_tests",
            "args": {"test_code": TEST_DRAFT, "path": "src/samples/sample2.py"},
            "id": "call_2",
        }]),
        AIMessage(content=TEST_DRAFT),
    ]))
    agent = build_agent(model=model)

    result = agent.invoke({"messages": [HumanMessage(content="Write tests for src/samples/sample2.py")]})

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert [m.name for m in tool_messages] == ["read_input", "run_tests"]
    assert '"passed": 1' in tool_messages[1].text
    assert modules == ["src/samples/sample2.py"]
