"""A deliberately small grammar for the opt-in, local speech shortcut."""

import re
import unicodedata
from itertools import pairwise

_PREFIX = re.compile(
    r"^(?:请|麻烦|帮我|帮忙|给我|在电脑上|操作电脑|用鼠标|在屏幕上|先|，|,|\s)+"
)
_CORRECT = re.compile(r"^(?:不对[,，。 ]*)?(?:改成|改为|换成)")
_UNSAFE = re.compile(
    r"[?？!！\n<>/\\@]|https?|www\.|不要|不用|别|不能|不许|不准|没有|先停|算了|等等|等一|改口|不对|其实|"
    r"取消|撤回|如果|除非|或者|还是|怎么|如何|能否|能不能|可以吗|吗|为什么|解释|读出|举例|"
    r"上次|之前|刚才|上一个|下一个|这个|那个|哪[个里]|一样|重复|继续|原来|他说|我说|说一下|"
    r"不要|不能|不想|并非|并不|可以不|不是|先不|不太|不能|不行|不要再|不然|暂时|也许|可能|应该|可否|是否|会不会|"
    r"发送|发给|发出|发消息|发表|转发|分享|回复|提交|确认|确定|同意|接受|许可|允许|授权|批准|"
    r"下单|结算|支付|付款|付费|购买|交易|转账|红包|充值|订阅|预订|退订|购物车|删除|移除|清空|"
    r"覆盖|替换|清理|重置|格式化|新建|创建|发布|上传|下载|导出|保存|安装|卸载|更新|启动|运行|执行|"
    r"关闭|退出|关机|重启|登录|注销|密码|口令|账户|账号|安全|权限|隐私|验证码|密钥|粘贴|输入|填入|"
    r"写入|填写|键入|文件|终端|脚本|命令|链接|通话|拨打|呼叫|邮件|加入|开始|结束|按钮并|发给|发一|给他|给她|"
    r"send|submit|save|pay|install|delete|remove|buy|confirm|allow|accept|publish|run|login|transfer|ok\b",
    re.IGNORECASE,
)
_VERB = re.compile(r"^(?:点击|点一下|点选|选中|选择|切换到|切到|筛选出?|找到|查看|预览|勾选)")
_OPEN = re.compile(r"^打开.{0,24}(?:预览|详情|概览|标签页?|选项卡|面板|列表|菜单|下拉框)$")
_JOIN = re.compile(r"(?:[，,。；;]|然后|接着|最后|再(?=选择|点|打开|查看|切|选中|把)|并(?=选择|点|打开|查看|切|选中|把))+")
_TRAILING = re.compile(r"(?:的|和|或|再|然后|最后|并且|接着|改为|改成|设为|设置成|点击|选择|选中|切换到|打开|右侧|左侧|屏幕|电脑)$")
_END_STOP = re.compile(r"(?:算了[，, ]*)?(?:不要(?:再|继续)?(?:点|点击|操作|执行|操作电脑)|别点了|停下来|停止操作)$")


def clean(text):
    return unicodedata.normalize("NFKC", text).strip(" \r\n\t，。,.")


def veto(text):
    return bool(_END_STOP.search(clean(text)))


def _parts(text):
    return [item.strip() for item in _JOIN.split(text) if item.strip()]


def clear_goal(text):
    """Complete, self-contained Chinese view/selection requests. Never accept a partial as a task."""
    text = _PREFIX.sub("", _CORRECT.sub("", clean(text)))
    if not 3 <= len(text) <= 100 or _UNSAFE.search(text) or _TRAILING.search(text):
        return ""
    parts = _parts(text)
    if not parts or len(parts) > 5:
        return ""
    for i, part in enumerate(parts):
        if (match := _VERB.match(part)) and 0 < len(part[match.end():].strip()) <= 32:
            continue
        if _OPEN.fullmatch(part):
            continue
        # Only reversible edits to a selected graphic, or a view-local count.
        if i and re.fullmatch(r"把?它?的?(?:颜色|填充色)(?:设为|改为|改成|设置为).{1,8}色", part):
            continue
        if i and _COUNT.fullmatch(part):
            continue
        return ""
    return text


_COUNT = re.compile(r"把?[它他]?的?(数量|份数|人数|件数|页数|张数|个数)(增加|减少)([一二两三四五1-5])[个件份人张页]?")


def adjustment(goal):
    parts = _parts(goal)
    if (len(parts) not in (2, 3) or not (match := _COUNT.fullmatch(parts[1]))
            or len(parts) == 3 and not _OPEN.fullmatch(parts[2])):
        return None
    n = match[3].replace("两", "二")
    amount = int(n) if n.isdigit() else "一二三四五".index(n) + 1
    return match[1], amount if match[2] == "增加" else -amount, parts[2][2:] if len(parts) == 3 else ""


def requested_steps(text):
    parts = _parts(text)
    if len(parts) == 2 and comparison(parts[0]) and re.fullmatch(r"(?:打开|查看)[他它]?的?详情", parts[1]):
        return 1
    return len(parts)


def first_clause(text):
    parts = _parts(_PREFIX.sub("", _CORRECT.sub("", clean(text))))
    return parts[0] if parts else ""


def comparison(text):
    clause = first_clause(text)
    if not clear_goal(clause) or _UNSAFE.search(text):
        return ""
    if not re.search(r"最[多大高小少低贵快慢早晚长短]|最便宜", clause):
        return ""
    # Ask for a read-only candidate only once the comparison has a subject.
    if not re.search(r"的[\w]{2,10}$", clause):
        return ""
    return clause


def size_target(text, labels):
    """Resolve an explicit, unique size among objects of the same kind."""
    match = re.fullmatch(r"(?:选中|选择|点击)(?:面积|尺寸|体积)?最([大小])的(.{2,12})", first_clause(text))
    if not match:
        return None
    size, shape = match.groups()
    objects = [(x, y, label[:-len(shape)]) for x, y, label in labels if label.endswith(shape)]
    if len(objects) < 2 or any(not desc.endswith(("大", "中", "小")) for _, _, desc in objects):
        return None
    chosen = [(x, y) for x, y, desc in objects if desc.endswith(size)]
    return chosen[0] if len(chosen) == 1 else None


def table_target(clause, labels, table):
    """Only rank complete, numeric, unambiguous columns with matching visible row controls."""
    from decimal import Decimal

    query = re.fullmatch(r"(.+?)最([高低多少大小])的(.+)", _VERB.sub("", clause))
    if not query or not isinstance(table, str) or len(table) > 6000:
        return None
    field, order, subject = query.groups()
    rows = [[clean(cell) for cell in line.strip().strip("|").split("|")] for line in table.strip().splitlines()]
    if not 3 <= len(rows) <= 65:
        return None
    columns = [re.sub(r"\(.*?\)$", "", cell) for cell in rows.pop(0)]
    if not 2 <= len(columns) <= 20 or subject != columns[0] or any(len(row) != len(columns) for row in rows):
        return None
    keys = [i for i, column in enumerate(columns) if column and field.endswith(column)]
    if len(keys) != 1 or not keys[0]:
        return None
    key = keys[0]
    condition = field[:-len(columns[key])]
    if condition and len({i for row in rows for i, cell in enumerate(row) if cell == condition}) != 1:
        return None
    points = []
    values = []
    for row in rows:
        name = row[0]
        candidates = [(x, y) for x, y, s in labels if name and not _UNSAFE.search(s)
                      and (s == name or re.fullmatch(re.escape(name) + r"[-— :：]+(?:查看|打开)?(?:详情|预览|明细)", s))]
        if len(candidates) != 1 or candidates[0] in points or not re.fullmatch(r"-?\d{1,14}(?:\.\d{1,6})?", row[key]):
            return None
        points.append(candidates[0])
        if not condition or condition in row:
            values.append((Decimal(row[key]), candidates[0]))
    # A truncated table might leave out the winner. Cross-check the number of
    # visible row controls and their vertical order against the independent read.
    row_controls = sum(bool(re.search(r"[-— :：]+(?:查看|打开)?(?:详情|预览|明细)$", s)) for _, _, s in labels)
    if row_controls and row_controls != len(rows):
        return None
    if not values or any(a[1] >= b[1] for a, b in pairwise(points)):
        return None
    values.sort(reverse=order in "高多大")
    if len(values) > 1 and values[0][0] == values[1][0]:
        return None
    return values[0][1]


def next_target(text, index, labels, width, height):
    parts = _parts(text)
    if not 0 < index < len(parts) <= 4:
        return None
    phrase = parts[index]
    if _OPEN.fullmatch(phrase):
        phrase = "选择" + phrase[2:]
    elif color := re.fullmatch(r"把?它?的?(?:颜色|填充色)(?:设为|改为|改成|设置为)(.{1,8}色)", phrase):
        phrase = "选择" + color[1]
    return target(phrase, labels, width, height)


def _name(s):
    return re.sub(r"\s+", "", clean(s)).replace("原点", "圆点").replace("圆形", "圆点").casefold()


def target(text, labels, width, height):
    """Only one literal, visible item may match. Never guess between duplicate labels."""
    phrase = first_clause(text)
    if not re.match(r"^(?:点击|点一下|点选|选中|选择|切换到|切到|勾选)", phrase):
        return None
    phrase = _VERB.sub("", phrase)
    name = _name(re.sub(r"^(?:电脑)?屏幕(?:上|中)?的?", "", phrase))
    side = re.match(r"^(左|右|上|下)(?:侧|边|方)的?", name)
    if side:
        name = name[side.end():]
    name = re.sub(r"(?:按钮|选项卡|选项|标签页?)$", "", name).strip("「」“”\"")
    if len(name) < 2 or _UNSAFE.search(name):
        return None
    matches = [(x, y) for x, y, label in labels if _name(label) == name]
    if len(matches) != 1:
        return None
    x, y = matches[0]
    if side and not {"左": x < width / 2, "右": x > width / 2,
                     "上": y < height / 2, "下": y > height / 2}[side[1]]:
        return None
    return x, y
