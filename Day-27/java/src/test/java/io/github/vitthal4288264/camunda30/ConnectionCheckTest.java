package io.github.vitthal4288264.camunda30;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.io.PrintStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Runs the real client against a small stand-in HTTP server on the loopback interface. It checks what the client
 * sends. It is not a Camunda cluster and proves nothing about one.
 */
class ConnectionCheckTest {

    private static final String TOPOLOGY = """
            {"brokers":[{"nodeId":0,"host":"127.0.0.1","port":26501,"version":"8.10.13","partitions":[]}],
             "clusterId":"stub","clusterSize":1,"partitionsCount":1,"replicationFactor":1,
             "gatewayVersion":"8.10.13","lastCompletedChangeId":""}
            """;

    private record Seen(String method, String path, String authorization, String body) {
    }

    private final List<Seen> requests = new CopyOnWriteArrayList<>();
    private final ByteArrayOutputStream out = new ByteArrayOutputStream();
    private final ByteArrayOutputStream err = new ByteArrayOutputStream();
    /** The Authorization header the stand-in accepts on the topology route, or null to accept anything. */
    private volatile String requiredAuthorization;
    private HttpServer server;
    private String base;

    @BeforeEach
    void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            Seen seen = record(exchange);
            if (seen.path().equals("/token")) {
                answer(exchange, 200, "application/json",
                        "{\"access_token\":\"stub-token\",\"token_type\":\"Bearer\",\"expires_in\":3600}");
            } else if (!seen.path().equals("/v2/topology")) {
                answer(exchange, 404, "application/problem+json", "{\"title\":\"NOT_FOUND\",\"status\":404}");
            } else if (requiredAuthorization != null && !requiredAuthorization.equals(seen.authorization())) {
                answer(exchange, 401, "application/problem+json", "{\"title\":\"UNAUTHORIZED\",\"status\":401}");
            } else {
                answer(exchange, 200, "application/json", TOPOLOGY);
            }
        });
        server.start();
        base = "http://127.0.0.1:" + server.getAddress().getPort();
    }

    @AfterEach
    void stop() {
        server.stop(0);
    }

    private Seen record(HttpExchange exchange) throws IOException {
        Seen seen = new Seen(exchange.getRequestMethod(), exchange.getRequestURI().getPath(),
                exchange.getRequestHeaders().getFirst("Authorization"),
                new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
        requests.add(seen);
        return seen;
    }

    private static void answer(HttpExchange exchange, int status, String type, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", type);
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream stream = exchange.getResponseBody()) {
            stream.write(bytes);
        }
    }

    private int check(Map<String, String> extra) {
        Map<String, String> env = new HashMap<>(extra);
        env.putIfAbsent("CAMUNDA_REST_ADDRESS", base);
        return ConnectionCheck.run(env, new PrintStream(out, true, StandardCharsets.UTF_8),
                new PrintStream(err, true, StandardCharsets.UTF_8));
    }

    private static String basic(String user, String password) {
        return "Basic " + Base64.getEncoder().encodeToString((user + ":" + password).getBytes(StandardCharsets.UTF_8));
    }

    private List<Seen> requestsTo(String path) {
        List<Seen> matching = new ArrayList<>(requests);
        matching.removeIf(seen -> !seen.path().equals(path));
        return matching;
    }

    @Test
    void asksForTheTopologyUnderV2WithoutCredentials() {
        assertEquals(ConnectionCheck.CONNECTED, check(Map.of()), err.toString(StandardCharsets.UTF_8));

        Seen request = requestsTo("/v2/topology").getFirst();
        assertEquals("GET", request.method());
        assertEquals(null, request.authorization());
        assertTrue(out.toString(StandardCharsets.UTF_8).contains("connected: gateway 8.10.13, 1 broker(s)"));
    }

    @Test
    void sendsBasicCredentialsAndDoesNotPrintThePassword() {
        requiredAuthorization = basic("demo", "hunter2");

        int code = check(Map.of("CAMUNDA_BASIC_AUTH_USERNAME", "demo", "CAMUNDA_BASIC_AUTH_PASSWORD", "hunter2"));

        assertEquals(ConnectionCheck.CONNECTED, code, err.toString(StandardCharsets.UTF_8));
        assertFalse(out.toString(StandardCharsets.UTF_8).contains("hunter2"));
    }

    @Test
    void aRejectedPasswordIsAConnectionFailure() {
        requiredAuthorization = basic("demo", "hunter2");

        int code = check(Map.of("CAMUNDA_BASIC_AUTH_USERNAME", "demo", "CAMUNDA_BASIC_AUTH_PASSWORD", "wrong"));

        assertEquals(ConnectionCheck.CONNECTION_FAILED, code);
        assertTrue(err.toString(StandardCharsets.UTF_8).startsWith("connection failed:"));
    }

    @Test
    void fetchesAnOidcTokenAndSendsItAsABearerToken() {
        requiredAuthorization = "Bearer stub-token";

        int code = check(Map.of(
                "CAMUNDA_CLIENT_ID", "worker",
                "CAMUNDA_CLIENT_SECRET", "top-secret",
                "CAMUNDA_TOKEN_AUDIENCE", "orchestration",
                "CAMUNDA_AUTHORIZATION_SERVER_URL", base + "/token"));

        assertEquals(ConnectionCheck.CONNECTED, code, err.toString(StandardCharsets.UTF_8));
        Seen token = requestsTo("/token").getFirst();
        assertEquals("POST", token.method());
        assertTrue(token.body().contains("grant_type=client_credentials"), "token request body");
        assertTrue(token.body().contains("audience=orchestration"), "token request body");
        assertFalse(out.toString(StandardCharsets.UTF_8).contains("top-secret"));
    }

    @Test
    void badSettingsStopBeforeAnyRequest() {
        int code = check(Map.of("CAMUNDA_BASIC_AUTH_USERNAME", "demo"));

        assertEquals(ConnectionCheck.BAD_CONFIGURATION, code);
        assertTrue(err.toString(StandardCharsets.UTF_8).contains("CAMUNDA_BASIC_AUTH_PASSWORD"));
        assertTrue(requests.isEmpty());
    }
}
