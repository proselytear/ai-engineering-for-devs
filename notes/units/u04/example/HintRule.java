package notes;

import java.util.List;

final class HintRule {
    static boolean mayAsk(String q, int status, List<Long> ids) {
        return status == 200 && q != null && !q.isEmpty() && ids.isEmpty();
    }

    static boolean matches(String value, List<String> titles) {
        return titles.stream().anyMatch(title -> title.contains(value));
    }
}
