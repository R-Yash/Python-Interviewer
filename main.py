import os
from typing import Literal

from pydantic_ai import Agent, RunContext
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.models.google import GoogleModel

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import InMemorySaver

from google import genai
import logfire
from dotenv import load_dotenv

from models import GraphState, InterviewInput, InterviewOutput, EvalInput
from prompts import INTERVIEW_INSTRUCTIONS, EVALUATOR_INSTRUCTIONS

logfire.configure()
logfire.instrument_pydantic_ai()
load_dotenv()

provider = GoogleProvider(api_key=os.getenv("GOOGLE_API_KEY"))
model = GoogleModel("gemini-2.5-flash", provider=provider)
client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY"))

TOTAL_QUESTIONS = 5


interviewer_agent = Agent(
    model,
    deps_type=InterviewInput,
    output_type=InterviewOutput,
    retries=5,
    system_prompt=INTERVIEW_INSTRUCTIONS,
)

evaluator_agent = Agent(
    model,
    deps_type=EvalInput,
    output_type=int,
    retries=5,
    system_prompt=EVALUATOR_INSTRUCTIONS,
)

@interviewer_agent.tool
def ask_question(
    ctx: RunContext[InterviewInput], level: Literal["EASY", "MEDIUM", "HARD"]
) -> str:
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

    response = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)

    return response.text


def node_interviewer(state: GraphState) -> GraphState:
    """
    Conducts the interview by running the interviewer agent.
    The agent determines difficulty based on progress and asks questions.
    """
    agent_input = InterviewInput(
        candidate_message=state['last_message'] or "Ready to start"
    )

    result = interviewer_agent.run_sync(
        f"Progress: {state['curr_question']}/{TOTAL_QUESTIONS}\nCandidate: {state['last_message'] or 'Ready to start'}",
        deps=agent_input,
    )

    output = result.output
    updates = {}
    if output.question:
        updates["questions"] = state['questions'] + [output.question]
        updates["curr_question"] = state['curr_question'] + 1
        updates["last_message"] = output.question

    if output.message:
        updates["last_message"] = output.message

    return updates


def node_evaluator(state: GraphState) -> GraphState:
    """
    Evaluates all candidate answers and assigns scores.
    """
    score_array = []
    for question, answer in zip(state['questions'], state['answers']):
        eval_input = EvalInput(question=question, answer=answer)
        result = evaluator_agent.run_sync(
            f"Evaluate this answer:\nQuestion: {question}\nAnswer: {answer}",
            deps=eval_input,
        )
        score = result.output
        if not isinstance(score, int) or score < 1 or score > 5:
            score = 1
        score_array.append(score)

    return {"score_evaluation": score_array}


def node_summary(state: GraphState) -> GraphState:
    """
    Generates and displays the final interview summary.
    """
    total_score = sum(state.get("score_evaluation", []))
    max_score = len(state.get("score_evaluation", [])) * 5
    percentage = (total_score / max_score * 100) if max_score > 0 else 0

    print("\n" + "=" * 60)
    print("INTERVIEW EVALUATION SUMMARY")
    print("=" * 60)
    print(f"\nCandidate: {state['name']}")
    print(f"Questions Answered: {len(state['answers'])}")
    print(f"\nTotal Score: {total_score}/{max_score} ({percentage:.1f}%)")
    print("\nDetailed Breakdown:")
    print("-" * 60)

    for i, (question, answer, score) in enumerate(
        zip(state["questions"], state["answers"], state.get("score_evaluation", [])), 1
    ):
        print(f"\nQ{i}: {question}")
        print(f"A{i}: {answer}")
        print(f"Score: {score}/5")

    print("\n" + "=" * 60)

    return {}


def route_after_interviewer(state: GraphState) -> Literal["interviewer", "evaluator"]:
    if state['curr_question'] >= TOTAL_QUESTIONS or state['done']:
        return "evaluator"
    return "interviewer"


graph = StateGraph(GraphState)

graph.add_node("interviewer", node_interviewer)
graph.add_node("evaluator", node_evaluator)
graph.add_node("summary", node_summary)

graph.set_entry_point("interviewer")
graph.add_edge("evaluator", "summary")
graph.add_edge("summary", END)

graph.add_conditional_edges("interviewer", route_after_interviewer)

memory = InMemorySaver()
app = graph.compile(checkpointer=memory, interrupt_after=["interviewer"])


def run_interview():
    """Run an interactive interview session."""
    print("=" * 60)
    print("Python Interview Simulator")
    print("=" * 60)

    candidate_name = input("\nEnter your name: ").strip()
    if not candidate_name:
        candidate_name = "Candidate"

    thread_id = {"configurable": {"thread_id": "interview_1"}}
    initial_state = GraphState(
        name=candidate_name,
        questions=[],
        answers=[],
        curr_question=0,
        done=False,
        score_evaluation=[],
        last_message=None,
    )

    print(f"\nWelcome, {candidate_name}! Let's begin the interview.\n")

    first_run = True
    while True:
        # Stream the graph execution
        if first_run:
            # First run with initial state
            for event in app.stream(initial_state, thread_id, stream_mode="updates"):
                pass  # Process events silently
            first_run = False
        else:
            # Continue from where we left off
            for event in app.stream(None, thread_id, stream_mode="updates"):
                pass  # Process events silently

        # Get the current state after execution
        current_state = app.get_state(thread_id)
        state_value = current_state.values

        # Display interviewer's message/question
        if state_value.get("last_message"):
            print(f"\nInterviewer: {state_value['last_message']}\n")

        # Check if interview is complete
        if state_value.get("curr_question", 0) >= TOTAL_QUESTIONS:
            break

        # Get candidate's response
        response = input("You: ").strip()
        if not response:
            response = "I'm not sure."

        # Store the answer and update state
        updated_state = {
            "answers": state_value.get("answers", []) + [response],
            "last_message": response,
        }

        # Update state and continue
        app.update_state(thread_id, updated_state)


if __name__ == "__main__":
    run_interview()
