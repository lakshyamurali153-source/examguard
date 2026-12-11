"""Kafka: producer (sends raw events) + consumer (reads them, runs normaliser, saves to MySQL).

Flow:  camera / browser -> publish() -> Kafka topic -> consumer thread -> normaliser -> MySQL

If Kafka is not running, publish() falls back to "direct mode" (normaliser called straight away)
so the demo never freezes. The dashboard shows which mode is active.
"""
import json
import threading
import time

import config
import database
import normaliser

status = {"connected": False, "error": None, "sent": 0, "processed": 0}
_producer = None
_store = database.MySQLStore()


def init_kafka():
    global _producer
    try:
        from kafka import KafkaAdminClient, KafkaProducer
        from kafka.admin import NewTopic
        from kafka.errors import TopicAlreadyExistsError

        admin = KafkaAdminClient(bootstrap_servers=config.KAFKA_SERVER, request_timeout_ms=5000)
        try:
            admin.create_topics([NewTopic(config.KAFKA_TOPIC, num_partitions=1, replication_factor=1)])
        except TopicAlreadyExistsError:
            pass
        admin.close()

        _producer = KafkaProducer(
            bootstrap_servers=config.KAFKA_SERVER,
            value_serializer=lambda d: json.dumps(d).encode("utf-8"),
            acks="all", retries=3)
        status.update(connected=True, error=None)
        threading.Thread(target=_consume, daemon=True).start()
    except Exception as e:                       # Kafka not running etc.
        status.update(connected=False, error=str(e)[:120])
        print("Kafka unavailable, using direct mode:", e)


def publish(raw):
    """Send one raw event. Returns a small dict describing what happened."""
    if status["connected"]:
        try:
            _producer.send(config.KAFKA_TOPIC, raw).get(timeout=5)
            status["sent"] += 1
            return {"via": "kafka", "queued": True}
        except Exception as e:
            status.update(connected=False, error=str(e)[:120])   # fall through to direct mode
    try:
        result = normaliser.process_event(raw, _store)
    except Exception as e:
        print("Direct processing failed:", e)
        return {"via": "direct", "result": "ERROR", "reason": str(e)}
    status["processed"] += 1
    return {"via": "direct", **result}


def _consume():
    from kafka import KafkaConsumer
    consumer = KafkaConsumer(
        config.KAFKA_TOPIC, bootstrap_servers=config.KAFKA_SERVER, group_id=config.KAFKA_GROUP,
        auto_offset_reset="earliest", enable_auto_commit=False,
        value_deserializer=lambda b: json.loads(b.decode("utf-8")))
    for msg in consumer:
        for attempt in range(3):                 # retry if MySQL is briefly down
            try:
                normaliser.process_event(msg.value, _store,
                                         meta={"partition": msg.partition, "offset": msg.offset})
                break
            except Exception as e:
                print(f"Processing failed (try {attempt + 1}/3):", e)
                time.sleep(2)
        consumer.commit()                        # tell Kafka "this message is done"
        status["processed"] += 1
