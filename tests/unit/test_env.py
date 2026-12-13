from trajgate.env import Call, Environment, parse_call
from trajgate.task import Task, tool_specs

CFG = {
    "GorillaFileSystem": {
        "root": {"ws": {"type": "directory", "contents": {"a.txt": {"type": "file", "content": "alpha\nbeta"}}}}
    }
}


def env() -> Environment:
    return Environment(CFG, ["GorillaFileSystem"])


def test_parse_positional_and_keyword():
    e = env()
    assert parse_call("sort('a.txt')", e) == Call("sort", {"file_name": "a.txt"})
    assert parse_call("tail(file_name='a.txt',lines=1)", e).args == {"file_name": "a.txt", "lines": 1}


def test_mutation_flags():
    e = env()
    assert e.execute(Call("ls", {})).mutated is False
    assert e.execute(Call("mkdir", {"dir_name": "d"})).mutated is True
    assert e.execute(Call("cd", {"folder": "d"})).mutated is False  # cwd is private state
    r = e.execute(Call("mkdir", {"dir_name": "d2", "bogus": 1}))
    assert r.error and not r.mutated


def test_unavailable_tool_is_rejected():
    e = env()
    r = e.execute(Call("sort", {"file_name": "a.txt"}), allowed={"ls"})
    assert r.error and "not available" in r.output


def test_same_state_detects_difference():
    a, b = env(), env()
    assert a.same_state(b)[0]
    a.execute(Call("touch", {"file_name": "n.txt"}))
    ok, diffs = a.same_state(b)
    assert not ok and diffs == ["GorillaFileSystem.root"]


def test_holdout_functions_hidden_until_their_turn(golden):
    t: Task = next(x for x in golden.values() if x.holdout)
    ((turn, names),) = list(t.holdout.items())[:1]
    before = {s["toolSpec"]["name"] for s in tool_specs(t, int(turn) - 1)}
    after = {s["toolSpec"]["name"] for s in tool_specs(t, int(turn))}
    assert not set(names) & before and set(names) <= after


def test_tool_schemas_are_json_schema(golden):
    t = next(iter(golden.values()))
    for spec in tool_specs(t, 0):
        schema = spec["toolSpec"]["inputSchema"]["json"]
        assert schema["type"] == "object"
        assert "dict" not in str(schema) or "'type': 'dict'" not in str(schema)


def test_mentions_do_not_leak_between_environments():
    # upstream BFCL stored the mutable default list in the tweet; `mention` then leaked into later tweets
    def fresh() -> Environment:
        e = Environment({"TwitterAPI": {"username": "u", "password": "p", "authenticated": True}}, ["TwitterAPI"])
        return e

    a = fresh()
    first = a.execute(Call("post_tweet", {"content": "x"}))
    assert not first.error
    a.execute(Call("mention", {"tweet_id": 0, "mentioned_usernames": ["@leak"]}))
    out = fresh().execute(Call("post_tweet", {"content": "y"})).output
    assert '"mentions": []' in out
