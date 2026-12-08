import os
import json
import sqlite3
import time
import pika
import requests

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "rabbitmq")
USER_SERVICE_URL = os.getenv("USER_SERVICE_URL", "http://user-service:5001")
LLM_SERVICE_URL = os.getenv("LLM_SERVICE_URL", "http://llm-service:5002")
QUERY_DB = os.getenv("QUERY_DB", "/data/query.db")
QUEUE = "query_queue"

def setup_rabbitmq_consumer():
    print("Starting RabbitMQ Consumer...")
    while True:
        try:
            # Establish connection
            connection = pika.BlockingConnection(
                pika.ConnectionParameters(host=RABBITMQ_HOST, heartbeat=0)
            )
            channel = connection.channel()
            
            # Declare queue and set QoS
            channel.queue_declare(queue=QUEUE, durable=True)
            channel.basic_qos(prefetch_count=1)
            
            # Set callback
            channel.basic_consume(queue=QUEUE, on_message_callback=process)
            
            print(" [*] Waiting for messages. To exit press CTRL+C")
            channel.start_consuming()
            
        except pika.exceptions.AMQPConnectionError:
            print("RabbitMQ not ready, retrying in 5 seconds...")
            time.sleep(5)
        except Exception as e:
            print(f"Unexpected error in consumer: {e}")
            time.sleep(5)

def get_llm_info(shortname):
    r = requests.get(f"{LLM_SERVICE_URL}/llm/{shortname}", timeout=5)
    r.raise_for_status()
    return r.json()


def refund_user(user_id, amount):
    requests.post(
        f"{USER_SERVICE_URL}/user/{user_id}/add_credits",
        json={"amount": amount},
        timeout=5
    )


def update_query_status(qid, status, response=None, error=None):
    with sqlite3.connect(QUERY_DB) as c:
        if response is not None:
            c.execute(
                "UPDATE queries SET status = ?, response = ? WHERE id = ?",
                (status, response, qid)
            )
        elif error is not None:
            c.execute(
                "UPDATE queries SET status = ?, error = ? WHERE id = ?",
                (status, error, qid)
            )
        else:
            c.execute(
                "UPDATE queries SET status = ? WHERE id = ?",
                (status, qid)
            )
        c.commit()

def call_llm(query_id, user_id, fullname, endpoint, prompt, cost):
    payload = {
        "model": fullname,
        "messages": [{"role": "user", "content": prompt}]
    }

    try:
        r = requests.post(endpoint, json=payload, timeout=5)
        r.raise_for_status()

        result = r.json()
        content = result["choices"][0]["message"]["content"]

        # Successful → save response
        update_query_status(query_id, "executed", response=content)
        return content

    except Exception as e:
        # Refund user when LLM fails
        refund_user(user_id, cost)
        update_query_status(query_id, "failed", error=str(e))
        raise

def process(ch, method, _, body):
    data = json.loads(body)

    qid = data["query_id"]
    user_id = data["user_id"]
    shortname = data["llm_shortname"]
    prompt = data["prompt"]

    print(f"Processing query {qid} ({shortname})...")

    try:
        # Get LLM details
        info = get_llm_info(shortname)
        fullname = info["fullname"]
        endpoint = info["endpoint"]
        cost = info["cost"]

        # Update to executing BEFORE calling LLM
        update_query_status(qid, "executing")

        # Perform LLM call
        call_llm(qid, user_id, fullname, endpoint, prompt, cost)

    finally:
        # Always ACK
        ch.basic_ack(delivery_tag=method.delivery_tag)

if __name__ == "__main__":
    setup_rabbitmq_consumer()