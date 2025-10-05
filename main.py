import os
import json
from typing import List, Literal, Set, Optional, TypedDict, Annotated
from datetime import datetime

from pydantic import BaseModel, Field
from pydantic_ai import Agent, RunContext
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.models.google import GoogleModel

from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.memory import InMemorySaver

from google import genai
import logfire
from dotenv import load_dotenv

from models import GraphState, InterviewInput, InterviewOutput
from prompts import INTERVIEW_INSTRUCTIONS
from IPython.display import Image, display

logfire.configure()  
logfire.instrument_pydantic_ai()
load_dotenv()

provider = GoogleProvider(api_key=os.getenv("GOOGLE_API_KEY"))
model = GoogleModel('gemini-2.5-flash', provider=provider)
client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY"))

TOTAL_QUESTIONS = 5


interviewer_agent = Agent(
    model,
    deps_type=InterviewInput,
    output_type=InterviewOutput,
    retries=5,
    instructions=INTERVIEW_INSTRUCTIONS
)

@interviewer_agent.tool
def ask_question(level:Literal['EASY','MEDIUM','HARD']) ->str:
    """
    Generates and asks a single Python interview question of a specific difficulty.

    Args:
        level: The difficulty of the question to generate.
    
    Returns:
        A string containing the interview question.
    """

    prompt = f"""
    You are a senior Python developer acting as an interviewer. 
    Your task is to generate one Python interview question based on the specified difficulty level.
    **Difficulty Level:** {level}
    **Format:** Return *only* the question text itself.
    Generate the question now.
    """

    response = client.models.generate_content(
        model="gemini-2.5-flash", contents=prompt
    )
    
    return response.text



def node_interviewer(state: GraphState) -> GraphState:
    # Detect start of interview vs. follow-up based on existing Q/A
    is_start = (
        (state.curr_question == 0)
        and (len(state.questions) == 0)
        and (len(state.answers) == 0)
    )

    # Latest candidate response (empty for start)
    latest_candidate_message = "" if is_start else (state.answers[-1] if state.answers else "")

    # Build a concise history summary for agent context
    if state.questions:
        history_parts: list[str] = []
        for idx, question in enumerate(state.questions):
            answer = state.answers[idx] if idx < len(state.answers) else ""
            history_parts.append(f"Q{idx+1}: {question}\nA{idx+1}: {answer}")
        history_text = "\n\n".join(history_parts)
    else:
        history_text = "No prior questions."

    # Compose the user prompt to provide context; the agent can also use its tool
    # `ask_question(level)` per the instructions.
    user_prompt = (
        f"Candidate: {state.name}\n"
        f"Progress: {state.curr_question}/{TOTAL_QUESTIONS}\n"
        f"History so far:\n{history_text}\n\n"
        f"Latest candidate message:\n{latest_candidate_message}"
    )

    # Run the interviewer agent; pass candidate message via deps
    result = interviewer_agent.run_sync(
        user_prompt,
        deps=InterviewInput(candidate_message=latest_candidate_message),
    )

    output = result.output

    updated_questions = list(state.questions)
    updated_curr_question = state.curr_question
    updated_last_message = state.last_message

    # If the agent produced a new interview question, record it and advance
    if output and getattr(output, "question", None):
        updated_questions.append(output.question)
        updated_curr_question += 1
    elif output and getattr(output, "message", None):
        updated_last_message = output.message

    # Determine completion
    updated_done = updated_curr_question >= TOTAL_QUESTIONS or state.done

    return GraphState(
        name=state.name,
        questions=updated_questions,
        answers=state.answers,
        curr_question=updated_curr_question,
        done=updated_done,
        last_message=updated_last_message,
    )


def _run_cli():
    print("Python Interview Simulator\n")
    candidate_name = input("Enter candidate name: ").strip() or "Candidate"
    initial_state = GraphState(name=candidate_name, questions=[], answers=[], curr_question=0, done=False)

    # Thread config for checkpointing and stepwise execution
    import uuid
    thread = {"configurable": {"thread_id": str(uuid.uuid4())}}

    # First step: run graph until after interviewer
    app.invoke(initial_state.model_dump(), config=thread)

    while True:
        # Read current saved state
        saved = app.get_state(thread)
        curr = GraphState(**saved.state)

        # Show interviewer outputs
        if curr.last_message:
            print(f"Interviewer (message): {curr.last_message}")
        if curr.questions and len(curr.questions) > len(curr.answers):
            print(f"Interviewer (question {curr.curr_question}): {curr.questions[-1]}")

        if curr.done:
            break

        # Candidate responds
        candidate_reply = input("You: ")
        if candidate_reply.strip().lower() in {"quit", "exit"}:
            break

        # Merge new answer and resume to next interviewer step
        next_answers = list(curr.answers) + [candidate_reply]
        app.invoke({"answers": next_answers}, config=thread)

    print("\nInterview finished.")

def node_evaluator(state: GraphState) -> GraphState:
    pass

def node_summary(state: GraphState) -> GraphState:
    pass

def route_after_interviewer(state: GraphState) -> Literal["interviewer","evaluator"]:
    if state.curr_question >= TOTAL_QUESTIONS or state.done:
        return "evaluator"
    return "interviewer"

graph = StateGraph(GraphState)

graph.add_node("interviewer",node_interviewer)
graph.add_node("evaluator",node_evaluator)
graph.add_node("summary",node_summary)

graph.set_entry_point("interviewer")
graph.add_edge("evaluator","summary")
graph.add_edge("summary",END)

graph.add_conditional_edges(
    "interviewer",
    route_after_interviewer
)

checkpointer = InMemorySaver()
app = graph.compile(checkpointer=checkpointer, interrupt_after=["interviewer"])




if __name__ == "__main__":
    _run_cli()

