import json
import base64
import hashlib
from pathlib import Path
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from content_agent.agent import ContentAgent
from content_agent.compliance import Compliance, normalize
from content_agent.interaction import analyze
from content_agent.llm import ChatCompletions
from content_agent.models import InputError
from content_agent.server import Handler
from content_agent.strategy import Strategy
from content_agent.session import SessionStore
from content_agent.live import (
    DouyinCommentReceiver,
    DouyinWebhookAuthError,
    LiveCapture,
    HttpSnapshotAdapter,
)


ROOT = Path(__file__).resolve().parents[1]


def sample(name):
    return json.loads((ROOT / "examples" / f"{name}.json").read_text(encoding="utf-8"))


def sign_douyin_callback(headers, body, secret):
    keys = ("x-msg-type", "x-nonce-str", "x-roomid", "x-timestamp")
    canonical = "&".join(f"{key}={headers[key]}" for key in sorted(keys)).encode("utf-8")
    return base64.b64encode(
        hashlib.md5(
            canonical + body + secret.encode("ascii"),
            usedforsecurity=False,
        ).digest()
    ).decode("ascii")


class ServerFixture:
    def __init__(self, handler):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02})
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()


class QuietHandler(Handler):
    def log_message(self, *_):
        pass


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.agent = ContentAgent()

    def test_questions_aggregate_synonyms_and_match_facts(self):
        result = self.agent.decide(sample("questions"))
        topics = result["决策详情"]["话题"]
        self.assertEqual([(item["主题"], item["频次"]) for item in topics[:2]],
                         [("肤质适配", 3), ("价格与优惠", 2)])
        self.assertEqual(topics[1]["负面"], 1)
        command = result["实时指令"]
        self.assertEqual(command["优先级"], "高")
        self.assertIn("烟酰胺", command["建议话术"])
        self.assertNotIn("适合油皮", command["建议话术"])

    def test_shorthand_and_multi_topic_aggregation(self):
        topics = analyze(("怎么买？油皮能用吗？", "油性皮肤能用吗？", "这款气味浓吗？", "这款气味浓吗？"),
                         {"油皮": 2, "敏感肌": 2}, ())
        self.assertEqual({item.label: item.count for item in topics},
                         {"肤质适配": 2, "下单意向": 1, "其他重复问题": 2})

    def test_urgent_feedback_overrides_stage_change(self):
        result = self.agent.decide(sample("conflict"))
        detail = result["决策详情"]
        self.assertEqual(detail["当前阶段"], detail["建议阶段"])
        self.assertIn("（110）", detail["冲突处理"])
        self.assertIn("（68）", detail["冲突处理"])
        self.assertIn("停止使用", result["实时指令"]["建议话术"])

    def test_normal_transition_and_config_override(self):
        data = sample("conflict")
        data["弹幕数据"] = {}
        self.assertEqual(self.agent.decide(data)["决策详情"]["建议阶段"], "促单环节")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "strategy.json"
            path.write_text('{"到点切换分数": 150}', encoding="utf-8")
            custom = ContentAgent(strategy=Strategy(path))
            self.assertEqual(custom.decide(sample("conflict"))["决策详情"]["建议阶段"], "促单环节")

    def test_zero_stock_blocks_promotion_even_with_high_transition_score(self):
        data = sample("conflict")
        data["后台数据"]["库存"] = 0
        data["弹幕数据"]["最近30条弹幕"] = ["下单"] * 20
        data["弹幕数据"]["弹幕分析"] = {}
        result = self.agent.decide(data)
        self.assertIn("缺货", result["实时指令"]["建议话术"])
        self.assertEqual(result["决策详情"]["建议阶段"], "产品讲解")
        self.assertFalse(any(item["来源"] == "阶段切换" for item in result["决策详情"]["候选"]))

    def test_low_conversion_uses_backend_snapshot(self):
        data = sample("compliance")
        data["待审核话术"] = ""
        data["弹幕数据"] = {}
        result = self.agent.decide(data)
        self.assertIn("转化率 2%", result["实时指令"]["触发依据"])

    def test_draft_and_generated_facts_are_reviewed(self):
        result = self.agent.decide(sample("compliance"))
        command = result["实时指令"]
        self.assertEqual(command["合规检查"], "已替换")
        self.assertEqual(self.agent.compliance.scan(command["建议话术"]), ())
        self.assertIn("30 ml", command["建议话术"])
        self.assertEqual({item["编号"] for item in result["决策详情"]["合规命中"]}, {"GUAR", "PRICE"})
        data = sample("questions")
        data["商品数据"]["已核实信息"] = {"适用肤质": "绝不过敏！"}
        command = self.agent.decide(data)["实时指令"]
        self.assertEqual(command["合规检查"], "已替换")
        self.assertNotIn("绝不过敏", command["建议话术"])

    def test_compliance_dictionary_and_normalization(self):
        engine = Compliance()
        self.assertGreaterEqual(len({normalize(term) for rule in engine.rules for term in rule.terms}), 100)
        review = engine.review("宣称：１００％有！效。")
        self.assertEqual([hit.code for hit in review.findings], ["GUAR"])
        self.assertEqual(engine.scan(review.text), ())

    def test_bad_inputs_are_rejected(self):
        for payload in ([], {"直播状态": {"计划讲解时长": 0}},
                        {"后台数据": {"在线人数": True}}, {"后台数据": {"转化率": "101%"}}):
            with self.subTest(payload=payload):
                with self.assertRaises(InputError):
                    self.agent.decide(payload)
        self.assertEqual(self.agent.decide({})["实时指令"]["合规检查"], "通过")
        self.agent.decide({"商品数据": {"价格": 0.000001}})

    def test_http_and_cli_entrypoints(self):
        with ServerFixture(partial(QuietHandler, agent=self.agent)) as fixture:
            for route in ("/", "/app.js", "/styles.css", "/health", "/api/examples/questions"):
                with urlopen(fixture.url + route, timeout=3) as response:
                    self.assertEqual(response.status, 200, route)
                    self.assertTrue(response.read())
            headers = {"Content-Type": "application/json"}
            request = Request(fixture.url + "/api/decide",
                              data=json.dumps(sample("questions")).encode(), headers=headers)
            with urlopen(request, timeout=3) as response:
                self.assertEqual(json.load(response), self.agent.decide(sample("questions")))
            invalid_request = Request(fixture.url + "/api/decide", data=b"[]", headers=headers)
            with self.assertRaises(HTTPError) as error:
                urlopen(invalid_request, timeout=3)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
        env = {key: value for key, value in os.environ.items() if not key.startswith("CONTENT_AGENT_")}
        run = subprocess.run([sys.executable, "-m", "content_agent", "decide", "-"],
                             cwd=ROOT, input=json.dumps(sample("conflict")), encoding="utf-8",
                             env=env | {"PYTHONIOENCODING": "utf-8"}, capture_output=True, check=True)
        self.assertEqual(json.loads(run.stdout), self.agent.decide(sample("conflict")))

    def test_session_store_aggregates_repeated_topics_and_reports(self):
        store = SessionStore()
        first = self.agent.decide(sample("questions"))
        second = self.agent.decide(sample("questions"))
        store.record("live-001", sample("questions"), first)
        store.record("live-001", sample("questions"), second)

        summary = store.summary("live-001")
        self.assertEqual(summary["决策轮次"], 2)
        self.assertEqual(summary["重复话题"][0]["主题"], "肤质适配")
        self.assertGreaterEqual(summary["重复话题"][0]["累计频次"], 6)

        report = store.report("live-001")
        self.assertEqual(len(report["决策轨迹"]), 2)
        with self.assertRaises(ValueError):
            store.record("invalid id", sample("questions"), first)

    def test_http_session_endpoints(self):
        sessions = SessionStore()
        with ServerFixture(partial(QuietHandler, agent=self.agent, sessions=sessions)) as fixture:
            payload = sample("questions")
            payload["会话ID"] = "live-001"
            request = Request(
                fixture.url + "/api/decide",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urlopen(request, timeout=3) as response:
                result = json.load(response)
            self.assertEqual(result["会话摘要"]["决策轮次"], 1)

            with urlopen(fixture.url + "/api/sessions/live-001", timeout=3) as response:
                summary = json.load(response)
            self.assertEqual(summary["会话ID"], "live-001")

            with urlopen(fixture.url + "/api/sessions/live-001/report", timeout=3) as response:
                report = json.load(response)
            self.assertEqual(len(report["决策轨迹"]), 1)

    def test_live_capture_adapter_and_http_ingest(self):
        class SnapshotSource(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(sample("questions")).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        live = LiveCapture()
        sessions = SessionStore()
        with ServerFixture(SnapshotSource) as source:
            adapter = HttpSnapshotAdapter(source.url)
            self.assertEqual(adapter.fetch()["弹幕数据"]["最近30条弹幕"][0], "油皮能用吗？")

            with ServerFixture(partial(
                QuietHandler, agent=self.agent, sessions=sessions, live=live
            )) as fixture:
                connect = Request(
                    fixture.url + "/api/live/connect",
                    data=json.dumps({
                        "会话ID": "live-001",
                        "地址": source.url,
                    }).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(connect, timeout=3) as response:
                    status = json.load(response)
                self.assertEqual(status["采集状态"], "已连接")
                self.assertEqual(status["快照校验"], "通过")
                self.assertTrue(status["最近成功时间"])

                capture = Request(
                    fixture.url + "/api/live/capture",
                    data=json.dumps({"会话ID": "live-001"}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(capture, timeout=3) as response:
                    result = json.load(response)
                self.assertEqual(result["会话摘要"]["决策轮次"], 1)
                with urlopen(fixture.url + "/api/live/status/live-001", timeout=3) as response:
                    live_status = json.load(response)
                self.assertEqual(live_status["快照校验"], "通过")
                self.assertTrue(live_status["已接收快照"])

                ingest = Request(
                    fixture.url + "/api/live/ingest",
                    data=json.dumps({
                        "会话ID": "live-002",
                        **sample("conflict"),
                    }).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(ingest, timeout=3) as response:
                    ingested = json.load(response)
                self.assertIn("实时指令", ingested)

                disconnect = Request(
                    fixture.url + "/api/live/disconnect",
                    data=json.dumps({"会话ID": "live-001"}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(disconnect, timeout=3) as response:
                    status = json.load(response)
                self.assertEqual(status["采集状态"], "已断开")

    def test_live_connect_rejects_invalid_snapshot(self):
        class InvalidSnapshotSource(BaseHTTPRequestHandler):
            def do_GET(self):
                body = '{"直播状态":{"计划讲解时长":0}}'.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        with ServerFixture(InvalidSnapshotSource) as source:
            live = LiveCapture()
            with ServerFixture(partial(
                QuietHandler, agent=self.agent, live=live
            )) as fixture:
                connect = Request(
                    fixture.url + "/api/live/connect",
                    data=json.dumps({
                        "会话ID": "live-invalid",
                        "地址": source.url,
                    }).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(HTTPError) as error:
                    urlopen(connect, timeout=3)
                self.assertEqual(error.exception.code, 400)
                self.assertIn("快照字段校验失败", error.exception.read().decode())
                error.exception.close()
                self.assertEqual(live.status("live-invalid")["采集状态"], "未连接")

    def test_douyin_comment_callback_verifies_signature_deduplicates_and_builds_snapshot(self):
        secret = "local-test-secret"
        receiver = DouyinCommentReceiver(secret, "room-001", "snapshot-test-key-123")
        headers = {
            "x-msg-type": "live_comment",
            "x-nonce-str": "nonce-1",
            "x-roomid": "room-001",
            "x-timestamp": "1720000000000",
        }
        body = json.dumps([{
            "msg_id": "comment-1",
            "content": "能介绍一下这款产品吗？",
            "nickname": "不应保存的昵称",
            "sec_openid": "not-needed",
        }], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers["x-signature"] = sign_douyin_callback(headers, body, secret)

        self.assertEqual(receiver.receive(headers, body), 1)
        self.assertEqual(receiver.receive(headers, body), 0)
        snapshot = receiver.take_snapshot()
        self.assertEqual(snapshot["弹幕数据"]["最近弹幕"], ["能介绍一下这款产品吗？"])
        self.assertNotIn("nickname", json.dumps(snapshot))
        with self.assertRaises(DouyinWebhookAuthError):
            receiver.receive(headers, body + b" ")
        self.assertEqual(receiver.take_snapshot()["弹幕数据"]["最近弹幕"], [])

    def test_douyin_webhook_http_routes_require_valid_auth_and_return_snapshot(self):
        secret = "local-test-secret"
        receiver = DouyinCommentReceiver(secret, "room-001", "snapshot-test-key-123")
        headers = {
            "x-msg-type": "live_comment",
            "x-nonce-str": "nonce-2",
            "x-roomid": "room-001",
            "x-timestamp": "1720000000000",
        }
        body = json.dumps([{
            "msg_id": "comment-2",
            "content": "库存还有吗？",
        }], ensure_ascii=False).encode("utf-8")
        headers["x-signature"] = sign_douyin_callback(headers, body, secret)
        live = LiveCapture()

        with ServerFixture(partial(
            QuietHandler,
            agent=self.agent,
            live=live,
            douyin_comments=receiver,
        )) as fixture:
            callback = Request(
                fixture.url + "/api/live/douyin/callback",
                data=body,
                headers={"Content-Type": "application/json", **headers},
            )
            with urlopen(callback, timeout=3) as response:
                self.assertEqual(json.load(response), {"接收评论数": 1})

            snapshot_url = fixture.url + "/api/live/douyin/snapshot"
            with self.assertRaises(HTTPError) as error:
                urlopen(snapshot_url, timeout=3)
            self.assertEqual(error.exception.code, 401)
            error.exception.close()

            connect = Request(
                fixture.url + "/api/live/connect",
                data=json.dumps({
                    "会话ID": "douyin-live",
                    "地址": snapshot_url,
                    "API密钥": "snapshot-test-key-123",
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urlopen(connect, timeout=3) as response:
                self.assertEqual(json.load(response)["采集状态"], "已连接")

            capture = Request(
                fixture.url + "/api/live/capture",
                data=json.dumps({"会话ID": "douyin-live"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urlopen(capture, timeout=3) as response:
                result = json.load(response)
            self.assertEqual(result["会话摘要"]["决策轮次"], 1)
            self.assertEqual(
                live.latest("douyin-live")["弹幕数据"]["最近弹幕"],
                ["库存还有吗？"],
            )

    def test_model_protocol_and_invalid_response_fallback(self):
        received = []

        class MockModel(BaseHTTPRequestHandler):
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, self.headers.get("Authorization"), data))
                draft = {"开场编号": 2, "要点编号": [1]} if len(received) == 1 else {"开场编号": 99, "要点编号": [1]}
                body = json.dumps({"choices": [{"message": {"content": json.dumps(draft)}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        with ServerFixture(MockModel) as fixture:
            agent = ContentAgent(model=ChatCompletions(fixture.url + "/v1", "test-model", "test-token", 1))
            first = agent.decide(sample("questions"))
            second = agent.decide(sample("questions"))
        self.assertEqual(first["决策详情"]["生成方式"], "大模型")
        self.assertIn("我给大家补充一下", first["实时指令"]["建议话术"])
        self.assertEqual(second["决策详情"]["生成方式"], "规则回退")
        path, auth, payload = received[0]
        self.assertEqual((path, auth), ("/v1/chat/completions", "Bearer test-token"))
        self.assertNotIn("油皮能用吗", json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
