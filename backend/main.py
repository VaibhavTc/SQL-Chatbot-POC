from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import List, TypedDict, Annotated
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_community.utilities import SQLDatabase
from langchain.chains import create_sql_query_chain
from langchain_community.tools.sql_database.tool import QuerySQLDataBaseTool
from langgraph.graph import StateGraph, END
from sqlalchemy import create_engine
import os
from dotenv import load_dotenv
from fastapi.middleware.cors import CORSMiddleware
import operator

load_dotenv()

if not os.getenv("GOOGLE_API_KEY"):
    raise ValueError("GOOGLE_API_KEY not found in .env file")

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class QueryRequest(BaseModel):
    question: str

class Step(BaseModel):
    step: str
    detail: str

class QueryResponse(BaseModel):
    steps: List[Step]
    final_answer: str
    llm_responses: List[str]
    sql_queries: List[str]

DATABASE_URL = "sqlite:///crop_production.db"
engine = create_engine(DATABASE_URL)

llm = ChatGoogleGenerativeAI(
    model="gemini-2.5-flash",
    temperature=0,
    google_api_key=os.getenv("GOOGLE_API_KEY")
)

# Define AgentState for LangGraph workflow
class AgentState(TypedDict):
    question: str
    schema: str
    sql_query: str
    query_result: str
    final_answer: str
    steps: Annotated[List[Step], operator.add]  # Keep accumulating steps
    sql_queries: List[str]  # CHANGED: Remove operator.add to not accumulate
    llm_responses: List[str]  # CHANGED: Remove operator.add to not accumulate
    error: str
    retry_count: int


# Node 1: Connect and Retrieve Database Schema
def connect_and_retrieve_schema(state: AgentState) -> AgentState:
    """Connect to database and retrieve schema information"""
    try:
        db = SQLDatabase(engine)
        schema = db.get_table_info()
        return {
            **state,
            "schema": schema,
            "steps": [
                Step(step="Connecting to Database", 
                     detail="Establishing connection to the database to retrieve schema."),
                Step(step="Retrieved Schema", 
                     detail="Successfully retrieved the database schema.")
            ],
        }
    except Exception as e:
        return {
            **state,
            "error": str(e),
            "steps": [Step(step="Error Retrieving Schema", detail=str(e))],
        }

# Node 2: Generate SQL Query using LLM
def generate_sql_query(state: AgentState) -> AgentState:
    """Use LLM to generate SQL query from natural language"""
    try:
        db = SQLDatabase(engine)
        
        # Create a custom prompt to avoid automatic LIMIT addition
        from langchain_core.prompts import ChatPromptTemplate
        
        template = """Given an input question, create a syntactically correct SQLite query to run.
        
Database schema:
{table_info}

Question: {input}

Important instructions:
- Only use SELECT statements
- Do NOT add LIMIT clause unless the user specifically asks for a limited number of results
- Return ALL matching results by default
- Use proper SQL syntax for SQLite
- Return ONLY the SQL query without any explanation or markdown formatting

SQL Query:"""

        prompt = ChatPromptTemplate.from_template(template)
        
        # Get table info
        table_info = db.get_table_info()
        
        # Generate SQL using the custom prompt
        formatted_prompt = prompt.format(table_info=table_info, input=state["question"])
        response = llm.invoke(formatted_prompt)
        sql_query = response.content
        
        # Enhanced cleaning: remove markdown and extract SELECT statement
        sql_query = sql_query.replace("```sql", "").replace("```", "").strip()
        
        # Find the SELECT statement (case-insensitive)
        lines = sql_query.split('\n')
        sql_lines = []
        found_select = False
        
        for line in lines:
            line_stripped = line.strip()
            if line_stripped.upper().startswith('SELECT') or found_select:
                found_select = True
                sql_lines.append(line_stripped)
        
        # Join the lines back together
        sql_query = ' '.join(sql_lines) if sql_lines else sql_query
        sql_query = sql_query.strip()
        
        return {
            **state,
            "sql_query": sql_query,
            "sql_queries": [sql_query],  # Single item, not accumulating
            "steps": [
                Step(step="Generating SQL Query", 
                     detail=f"Generating SQL query for the question: '{state['question']}'"),
                Step(step="SQL Query Generated", 
                     detail=f"Generated SQL: {sql_query}")
            ],
        }
    except Exception as e:
        return {
            **state,
            "error": str(e),
            "steps": [Step(step="Error Generating SQL Query", detail=str(e))],
        }
# Node 3: Validate SQL Query
def validate_sql_query(state: AgentState) -> AgentState:
    """Validate the generated SQL query for safety and correctness"""
    sql = state["sql_query"]
    
    # Check if SQL is empty
    if not sql or len(sql.strip()) == 0:
        return {
            **state,
            "error": "Empty SQL query generated",
            "steps": [Step(step="Validation Failed", detail="Generated SQL is empty")],
        }
    
    # Check for dangerous operations
    dangerous_keywords = ["DROP", "DELETE", "TRUNCATE", "ALTER", "UPDATE", "INSERT", "CREATE"]
    sql_upper = sql.upper()
    if any(keyword in sql_upper for keyword in dangerous_keywords):
        return {
            **state,
            "error": f"Dangerous SQL operation detected: {sql}",
            "steps": [Step(step="Validation Failed", 
                          detail="SQL contains potentially dangerous operations")],
        }
    
    # Ensure it's a SELECT query
    if not sql_upper.strip().startswith("SELECT"):
        return {
            **state,
            "error": "Only SELECT queries are allowed",
            "steps": [Step(step="Validation Failed", 
                          detail="Query must be a SELECT statement")],
        }
    
    return {
        **state,
        "steps": [Step(step="SQL Validation Passed", 
                      detail="Query passed all safety checks")],
    }

# Node 4: Execute SQL Query
def execute_sql_query(state: AgentState) -> AgentState:
    """Execute the validated SQL query against the database"""
    try:
        db = SQLDatabase(engine)
        execute_query = QuerySQLDataBaseTool(db=db)
        
        # Execute the query
        result = execute_query.invoke(state["sql_query"])
        print("query", state["sql_query"])
        print("Final Answer:", result)
        return {
            **state,
            "query_result": str(result),
            "steps": [
                Step(step="Executing SQL Query", 
                     detail="Running the SQL query against the database."),
                Step(step="SQL Query Executed", 
                     detail=f"Query executed successfully. Result: {str(result)[:200]}...")
            ],
        }
    except Exception as e:
        return {
            **state,
            "error": str(e),
            "retry_count": state.get("retry_count", 0) + 1,
            "steps": [Step(step="Error Executing SQL Query", detail=str(e))],
        }

# Node 5: Generate Natural Language Answer
def generate_natural_language_answer(state: AgentState) -> AgentState:
    """Convert SQL query results into natural language answer"""
    try:
        prompt = f"""You are a helpful assistant that converts SQL query results into natural language.

Question: {state['question']}
SQL Query: {state['sql_query']}
Query Result: {state['query_result']}

Please provide a clear, concise natural language answer to the question based on the query result.
Do not include the SQL query in your answer, just provide the answer in a conversational way. If you do not find all the data asked in the question in the query result, then return the approapriate answer as humanized and conversational. I request you to generate the final answer only based on the sql query result and do not search internet for the answer. If query result is empty, respond accordingly without searching internet and without any technical information completely humanized and conversational."""

        response = llm.invoke(prompt)
        final_answer = response.content
        
        return {
            **state,
            "final_answer": final_answer,
            "llm_responses": [final_answer],
            "steps": [
                Step(step="Generating Final Answer", 
                     detail="Formatting the response to the user."),
                Step(step="Final Answer Generated", 
                     detail="Natural language answer created successfully.")
            ],
        }
    except Exception as e:
        # Fallback to raw result if LLM fails
        return {
            **state,
            "final_answer": f"Query Result: {state['query_result']}",
            "llm_responses": [state['query_result']],
            "steps": [Step(step="Answer Generation Warning", 
                          detail=f"Using raw result due to error: {str(e)}")],
        }

# Node 6: Handle Errors
def handle_error(state: AgentState) -> AgentState:
    """Handle any errors that occurred during the workflow"""
    error_message = state.get('error', 'Unknown error occurred')
    return {
        **state,
        "final_answer": f"I encountered an error while processing your query: {error_message}",
        "steps": [Step(step="Error Handled", 
                      detail=f"Workflow terminated due to error: {error_message}")],
    }

# Node 7: Retry SQL Generation
def retry_sql_generation(state: AgentState) -> AgentState:
    """Retry SQL generation with error context"""
    try:
        db = SQLDatabase(engine)
        
        # Enhanced prompt with error context
        retry_prompt = f"""Previous attempt to generate SQL failed with error: {state.get('error', 'Unknown error')}

Question: {state['question']}
Database Schema: {state.get('schema', '')}

Please generate a corrected SQL query. Ensure it:
1. Is a valid SELECT statement
2. Uses correct table and column names from the schema
3. Avoids the previous error

Generate ONLY the SQL query without any markdown formatting or explanation."""

        response = llm.invoke(retry_prompt)
        raw_sql = response.content.replace("```sql", "").replace("```", "").strip()
        
        # Extract SELECT statement
        lines = raw_sql.split('\n')
        sql_lines = []
        found_select = False
        
        for line in lines:
            line_stripped = line.strip()
            if line_stripped.upper().startswith('SELECT') or found_select:
                found_select = True
                sql_lines.append(line_stripped)
        
        sql_query = ' '.join(sql_lines) if sql_lines else raw_sql
        sql_query = sql_query.strip()
        
        return {
            **state,
            "sql_query": sql_query,
            "sql_queries": [sql_query],
            "error": "",  # Clear the error
            "steps": [
                Step(step="Retrying SQL Generation", 
                     detail=f"Attempting to generate corrected SQL (Attempt {state.get('retry_count', 0) + 1})"),
                Step(step="Retry SQL Generated", 
                     detail=f"Generated: {sql_query}")
            ],
        }
    except Exception as e:
        return {
            **state,
            "error": str(e),
            "steps": [Step(step="Retry Failed", detail=str(e))],
        }
        
# Conditional Edge Functions
def should_continue_after_schema(state: AgentState) -> str:
    """Decide next step after schema retrieval"""
    if state.get("error"):
        return "handle_error"
    return "generate_sql"

def should_continue_after_validation(state: AgentState) -> str:
    """Decide next step after validation"""
    if state.get("errorwhich"):
        return "handle_error"
    return "execute_sql"

def should_retry_after_execution(state: AgentState) -> str:
    """Decide whether to retry after execution failure"""
    retry_count = state.get("retry_count", 0)
    if state.get("error") and retry_count < 2:
        return "retry"
    elif state.get("error"):
        return "handle_error"
    return "generate_answer"

# Build the LangGraph workflow
workflow = StateGraph(AgentState)

# Add all nodes to the graph
workflow.add_node("connect_schema", connect_and_retrieve_schema)
workflow.add_node("generate_sql", generate_sql_query)
workflow.add_node("validate_sql", validate_sql_query)
workflow.add_node("execute_sql", execute_sql_query)
workflow.add_node("generate_answer", generate_natural_language_answer)
workflow.add_node("handle_error", handle_error)
workflow.add_node("retry_sql", retry_sql_generation)

# Set entry point
workflow.set_entry_point("connect_schema")

# Add conditional edges
workflow.add_conditional_edges(
    "connect_schema",
    should_continue_after_schema,
    {
        "generate_sql": "generate_sql",
        "handle_error": "handle_error"
    }
)

workflow.add_edge("generate_sql", "validate_sql")

workflow.add_conditional_edges(
    "validate_sql",
    should_continue_after_validation,
    {
        "execute_sql": "execute_sql",
        "handle_error": "handle_error"
    }
)

workflow.add_conditional_edges(
    "execute_sql",
    should_retry_after_execution,
    {
        "generate_answer": "generate_answer",
        "retry": "retry_sql",
        "handle_error": "handle_error"
    }
)

workflow.add_edge("retry_sql", "validate_sql")
workflow.add_edge("generate_answer", END)
workflow.add_edge("handle_error", END)

# Compile the graph
sql_agent_graph = workflow.compile()

@app.post("/query", response_model=QueryResponse)
async def query_database(request: QueryRequest):
    """
    Main endpoint to process natural language queries using LangGraph workflow.
    
    This endpoint demonstrates a complete SQL agent workflow with:
    - Schema retrieval and analysis
    - SQL query generation using LLM
    - Query validation for safety
    - Query execution with retry logic
    - Natural language response generation
    """
    # Initialize state
    initial_state = {
        "question": request.question,
        "schema": "",
        "sql_query": "",
        "query_result": "",
        "final_answer": "",
        "steps": [],
        "sql_queries": [],
        "llm_responses": [],
        "error": "",
        "retry_count": 0
    }
    
    try:
        # Execute the LangGraph workflow
        final_state = sql_agent_graph.invoke(initial_state)
        
        return QueryResponse(
            steps=final_state["steps"],
            final_answer=final_state["final_answer"],
            llm_responses=final_state["llm_responses"],
            sql_queries=final_state["sql_queries"]
        )
    except Exception as e:
        raise HTTPException(
            status_code=500, 
            detail=f"Workflow execution error: {str(e)}"
        )

@app.get("/")
async def root():
    """Root endpoint with API information"""
    return {
        "message": "AI-Powered SQL Querying Agent",
        "description": "Natural language to SQL query translation using LangGraph and LangChain",
        "endpoints": {
            "/query": "POST - Submit natural language questions",
            "/docs": "GET - API documentation",
            "/health": "GET - Health check"
        }
    }

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    try:
        db = SQLDatabase(engine)
        db.get_table_info()
        return {
            "status": "healthy",
            "database": "connected",
            "llm": "configured"
        }
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=f"Service unavailable: {str(e)}"
        )

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)