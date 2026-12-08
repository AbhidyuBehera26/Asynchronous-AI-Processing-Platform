import os
import sqlite3
import json
import uuid
import pika
import requests
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()

QUERY_DB = os.getenv("QUERY_DB")
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST")
USER_SERVICE_URL = os.getenv("USER_SERVICE_URL")
LLM_SERVICE_URL = os.getenv("LLM_SERVICE_URL")
QUEUE = "query_queue"
ch = None

class QueryRequest(BaseModel):
    user_id: int
    model: str
    prompt: str

def init_db():
    os.makedirs(os.path.dirname(QUERY_DB), exist_ok=True)
    with sqlite3.connect(QUERY_DB) as c:
        c.execute("""
        CREATE TABLE IF NOT EXISTS queries (
            id TEXT PRIMARY KEY,
            user_id INTEGER,
            llm_shortname TEXT,
            prompt TEXT,
            response TEXT,
            status TEXT,
            error TEXT
        )
        """)
        c.commit()

def setup_rabbitmq_producer():
    global ch
    # Establish blocking connection with heartbeats disabled
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(host=RABBITMQ_HOST, heartbeat=0)
    )
    # Connect to a channel
    ch = connection.channel()
    # Declare a durable queue
    ch.queue_declare(queue=QUEUE, durable=True)

def get_llm_info(shortname):
    try:
        # Make GET request to LLM service with 5 second timeout
        r = requests.get(f"{LLM_SERVICE_URL}/llm/{shortname}", timeout=5)
        
        # If LLM not found, return 404
        if r.status_code == 404:
            raise HTTPException(status_code=404, detail="LLM not found")
        
        # Parse and return JSON response
        return r.json()
    
    except requests.exceptions.RequestException:
        # Catch exceptions and raise 502 error
        raise HTTPException(status_code=502, detail="LLM service unavailable")

def deduct_user_credits(user_id, amount):
    try:
        r = requests.post(f"{USER_SERVICE_URL}/user/{user_id}/deduct_credits",
            json={"amount": amount}, timeout=5)
        if r.status_code == 400 or r.status_code == 404:
            raise HTTPException(status_code=r.status_code, detail=r.json().get("detail"))
    except requests.exceptions.RequestException as e:
        raise HTTPException(status_code=502, detail=f"User service unreachable: {e}")

def insert_query(q: QueryRequest):
    # Generate unique UUID
    query_id = str(uuid.uuid4())
    
    # Insert query into database
    with sqlite3.connect(QUERY_DB) as c:
        c.execute("""
            INSERT INTO queries (id, user_id, llm_shortname, prompt, status)
            VALUES (?, ?, ?, ?, ?)
        """, (query_id, q.user_id, q.model, q.prompt, "queued"))
        c.commit()
    
    # Return generated UUID
    return query_id

@app.on_event("startup")
def startup_event():
    init_db()
    setup_rabbitmq_producer()

@app.on_event("shutdown")
def shutdown_event():
    if ch:
        ch.close()

@app.post("/query")
def submit_query(q: QueryRequest):
    # Get LLM info and its cost
    llm_info = get_llm_info(q.model)
    cost = llm_info["cost"]
    
    # Deduct credits from user
    deduct_user_credits(q.user_id, cost)
    
    # Insert query into database and get query_id
    query_id = insert_query(q)
    
    # Create message dictionary
    message = {
        "query_id": query_id,
        "user_id": q.user_id,
        "llm_shortname": q.model,
        "prompt": q.prompt
    }
    
    # Publish as PERSISTENT message in JSON format
    ch.basic_publish(
        exchange='',
        routing_key=QUEUE,
        body=json.dumps(message),
        properties=pika.BasicProperties(
            delivery_mode=2  # Make message persistent
        )
    )
    
    # Return query_id and status
    return {"query_id": query_id, "status": "queued"}

@app.get("/query/{qid}")
def get_query(qid: str):
    with sqlite3.connect(QUERY_DB) as c:
        row = c.execute("""
            SELECT id, user_id, llm_shortname, prompt, response, status, error
            FROM queries WHERE id = ?
        """, (qid,)).fetchone()
        
        # If query not found, raise 404
        if row is None:
            raise HTTPException(status_code=404, detail="Query not found")
        
        # Return dictionary with all fields
        return {
            "id": row[0],
            "user_id": row[1],
            "llm_shortname": row[2],
            "prompt": row[3],
            "response": row[4],
            "status": row[5],
            "error": row[6]
        }