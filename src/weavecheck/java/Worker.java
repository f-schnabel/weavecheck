import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.mule.weave.v2.parser.phase.CompilationException;
import org.mule.weave.v2.runtime.DataWeaveResult;
import org.mule.weave.v2.runtime.DataWeaveScript;
import org.mule.weave.v2.runtime.DataWeaveScriptingEngine;
import org.mule.weave.v2.runtime.ScriptingBindings;

/**
 * Long-lived DataWeave evaluator: one JSON request per stdin line, one JSON response per stdout line.
 *
 * <p>Request: {@code {"script": "...", "inputs": [{"name", "mime", "data" (base64), "properties": {}}]}}.
 * Response: {@code {"status": "OK"|"COMPILE"|"RUNTIME", "mime", "data" (base64), "error"}}. Anything the engine
 * prints (DataWeave {@code log}) goes to stderr so stdout stays the protocol.
 */
public final class Worker {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final ObjectMapper JAVA_INPUT = new ObjectMapper()
            .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS);
    private static final DataWeaveScriptingEngine ENGINE = new DataWeaveScriptingEngine();
    private static final Map<String, DataWeaveScript> COMPILED = new LinkedHashMap<>(64, 0.75f, true) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, DataWeaveScript> eldest) {
            return size() > 256;
        }
    };

    private Worker() {}

    public static void main(String[] args) throws Exception {
        PrintStream protocol = new PrintStream(System.out, true, StandardCharsets.UTF_8);
        System.setOut(System.err);
        var reader = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        protocol.println("{\"status\":\"READY\"}");
        for (String line; (line = reader.readLine()) != null; ) {
            ObjectNode response;
            try {
                response = evaluate(JSON.readTree(line));
            } catch (Throwable e) {
                response = failure("RUNTIME", e);
            }
            protocol.println(JSON.writeValueAsString(response));
        }
    }

    private static ObjectNode evaluate(JsonNode request) throws Exception {
        ScriptingBindings bindings = ScriptingBindings.apply();
        List<String> names = new ArrayList<>();
        for (JsonNode input : request.path("inputs")) {
            Map<String, Object> properties = new HashMap<>();
            input.path("properties").fields().forEachRemaining(e -> properties.put(e.getKey(), e.getValue().asText()));
            String name = input.get("name").asText();
            String mime = input.get("mime").asText();
            byte[] data = Base64.getDecoder().decode(input.get("data").asText());
            // The Java reader expects maps, lists and scalars. A byte[] is itself a Java value.
            Object value = mime.equals("application/java") ? JAVA_INPUT.readValue(data, Object.class) : data;
            bindings.addBinding(name, value, mime, properties);
            names.add(name);
        }
        String script = request.get("script").asText();
        DataWeaveScript compiled;
        try {
            compiled = compile(script, names);
        } catch (CompilationException e) {
            return failure("COMPILE", e);
        }
        DataWeaveResult result;
        try {
            result = compiled.write(bindings);
        } catch (Throwable e) {
            return failure("RUNTIME", e);
        }
        ObjectNode response = JSON.createObjectNode();
        response.put("status", "OK");
        response.put("mime", result.getMimeType());
        response.put("data", Base64.getEncoder().encodeToString(bytes(result)));
        return response;
    }

    private static DataWeaveScript compile(String script, List<String> names) {
        String key = String.join(",", names) + "\n" + script;
        DataWeaveScript compiled = COMPILED.get(key);
        if (compiled == null) {
            compiled = ENGINE.compile(script, names.toArray(String[]::new));
            COMPILED.put(key, compiled);
        }
        return compiled;
    }

    private static byte[] bytes(DataWeaveResult result) throws Exception {
        Object content = result.getContent();
        if (content instanceof byte[] data) {
            return data;
        }
        if (content instanceof InputStream stream) {
            try (stream) {
                return stream.readAllBytes();
            }
        }
        return result.getContentAsString().getBytes(result.getCharset());
    }

    private static ObjectNode failure(String status, Throwable error) {
        ObjectNode response = JSON.createObjectNode();
        response.put("status", status);
        String message = error.getMessage() == null ? error.toString() : error.getMessage();
        response.put("error", message.strip());
        return response;
    }
}
