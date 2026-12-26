package notes;

import java.util.List;

final class HintRule {
    static boolean mayAsk(String q, int status, List<Long> ids) {
        // TODO. Для каких ответов исходного GET допустимо обратиться за подсказкой?
        return false;
    }

    static boolean matches(String value, List<String> titles) {
        // TODO. Форма уже проверена. Сможет ли B1 найти хотя бы один заголовок?
        return false;
    }
}
