from typing import List, Set, Optional, TypedDict, Annotated
from datetime import datetime
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

class GraphState(BaseModel):
    name: str
    questions: list[str]
    answers: list[str]
    curr_question: int = 0
    done: bool = False
    last_message: Optional[str] = None

class InterviewInput(BaseModel):
    candidate_message: str = Field(..., description="The candidate's response to the current question, instruction or message.")
    
class InterviewOutput(BaseModel):
    question: Optional[str] = Field(..., description="Current question asked by the interviewer.")
    message: Optional[str] = Field(..., description="A message by the interviewer. Can be anything other that intevriew question.")