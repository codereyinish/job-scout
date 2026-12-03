# How the AI part works

Notes I wrote while building this, so I understand every piece.

## Script, workflow or agent?

People call everything with an LLM an "agent". It helps to be more exact:

- **Script:** code decides every step. No AI.
- **Workflow:** code decides the steps, and an LLM does one or more of them. The LLM is a smart function: text in, answer out.
- **Agent:** the LLM decides the steps. You give it tools (functions it can ask you to run), it picks which one to call, sees the result, and keeps going in a loop until it's done.

**job-scout today is a workflow.** Code fetches, filters and loops. Claude does exactly one job: read a JD and report what's in it. That's on purpose. The steps never change, so there's nothing for a model to decide, and a fixed pipeline is cheaper, faster and easier to debug. Anthropic's own advice is to start with the simplest thing that works and only add autonomy when the task needs it.

The last section below shows how to turn one part into a real agent.

## The four pieces of any LLM feature

1. **Model.** Which Claude to call. We use `claude-haiku-5-5`, the cheapest one, because reading a JD and pulling out facts is an easy task.
2. **Prompt.** The instructions. Ours is in `scout/scorer.py` (`INSTRUCTIONS`) plus `profile.md`. It goes in the `system` field, which is the "who you are and how to behave" part. The JD goes in the `user` message.
3. **Output shape.** We pass a JSON schema in `output_config.format`. The API then guarantees the reply is JSON with exactly those fields. Without this, you get a paragraph and have to parse it, which breaks.
4. **Loop.** Who calls the model and how often. Here it's a plain `for` loop in `main.py`, one call per job.

## Why the model reports facts and code makes the decision

The schema asks for facts ("how many years does it ask for?", "does it need clearance?") plus a score. It does not ask "should Manish apply?".

Then `apply_verdict()` in plain Python says: more than 2 years, drop. Clearance, drop. That split matters:

- Rules are exact. A model might reason "4 years, but he's strong, keep it". Code won't.
- Rules are easy to change. Edit `max_years` in `config.yaml`; no prompt rewrite.
- You can test rules. `tests/test_scout.py` checks them without calling the API.

This "LLM extracts, code decides" pattern shows up everywhere in production AI systems.

## Why cheap filters come first

Every job dropped by `filters.py` is a job we don't pay Claude to read. Out of about 3,000 postings a day, only a few hundred reach the model. Put the cheapest check first, the expensive one last.

## Settings worth knowing

- `max_tokens=1024`: the most the model can write back. Our JSON is about 100 tokens, so this is plenty.
- `effort: "low"`: how hard the model thinks before answering. Low is fine for extraction and saves tokens.
- `cache_control`: marks the system prompt as reusable so repeat calls can read it from cache for less. It only kicks in once the prompt passes a minimum length.
- `ANTHROPIC_API_KEY`: the SDK reads it from the environment. Never put a key in code or commit it. On GitHub it lives in repo secrets.

## Making part of it a real agent

Some Simplify listings link to company sites where our simple page fetch returns junk (pages built with JavaScript, or a list page instead of the job). Today we just score what we got. An agent could handle it: give Claude a `fetch_page` tool and let it decide whether it needs to follow a link to find the real JD.

The core loop looks like this:

```python
tools = [{
    "name": "fetch_page",
    "description": "Download a web page and return its text.",
    "input_schema": {
        "type": "object",
        "properties": {"url": {"type": "string"}},
        "required": ["url"],
    },
}]

messages = [{"role": "user", "content": f"Find the full job description for: {job.url}"}]
while True:
    response = client.messages.create(model="claude-haiku-5-5", max_tokens=4096,
                                      tools=tools, messages=messages)
    messages.append({"role": "assistant", "content": response.content})
    if response.stop_reason != "tool_use":
        break  # the model is done and has written its answer
    results = []
    for block in response.content:
        if block.type == "tool_use":
            text = fetch_page_text(block.input["url"])  # we run the tool, not the model
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": text})
    messages.append({"role": "user", "content": results})
```

What makes it an agent: the model chooses whether to call the tool, which URL to pass, and when to stop. Our code just runs what it asks for and hands back the result. Things to add before trusting it: a max number of turns, a cap on page size, and only allowing URLs on the job's own domain.

## Exercises

1. Add five companies you like to `config.yaml` and run `python -m scout.main --dry-run`.
2. Add a `remote_ok` boolean to `SCHEMA` and show it in the sheet.
3. Write a test in `tests/test_scout.py` for a location that should fail, like "Toronto, ON".
4. Build the `fetch_page` agent above as `scout/agent.py` and use it only when `jd_was_readable` comes back false.
