import flet as ft
import sqlite3
import datetime
import pandas as pd
import random
from wordcloud import WordCloud
import matplotlib.pyplot as plt
from io import BytesIO, StringIO
from PIL import Image


# ===================== SQLite数据库 =====================
class WordDB:
    def __init__(self, db_file="words.db"):
        self.conn = sqlite3.connect(db_file, check_same_thread=False)
        self._init_tables()

    def _init_tables(self):
        c = self.conn.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS words (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            word TEXT NOT NULL,
            trans TEXT NOT NULL,
            add_date TEXT
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS study_plan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            word_id INTEGER,
            learn_date TEXT,
            next_review TEXT,
            stage INTEGER DEFAULT 0,
            wrong_cnt INTEGER DEFAULT 0,
            peek_cnt INTEGER DEFAULT 0,
            FOREIGN KEY(word_id) REFERENCES words(id)
        )""")
        self.conn.commit()

    def add_word(self, word: str, trans: str):
        today = str(datetime.date.today())
        c = self.conn.cursor()
        c.execute("INSERT INTO words(word,trans,add_date) VALUES (?,?,?)", (word.strip(), trans.strip(), today))
        wid = c.lastrowid
        c.execute("INSERT INTO study_plan(word_id,learn_date,next_review,stage) VALUES (?,?,?,0)", (wid, today, today))
        self.conn.commit()
        return wid

    def batch_import(self, lines: list):
        for w, t in lines:
            self.add_word(w, t)

    def get_today_plan(self):
        today = str(datetime.date.today())
        c = self.conn.cursor()
        c.execute("""
            SELECT sp.id, w.id, w.word, w.trans, sp.stage, sp.wrong_cnt, sp.peek_cnt
            FROM study_plan sp
            JOIN words w ON sp.word_id = w.id
            WHERE sp.next_review <= ?
        """, (today,))
        return c.fetchall()

    def get_today_errors(self):
        today = str(datetime.date.today())
        c = self.conn.cursor()
        c.execute("""
            SELECT DISTINCT sp.id, w.id, w.word, w.trans, sp.stage, sp.wrong_cnt, sp.peek_cnt
            FROM study_plan sp
            JOIN words w ON sp.word_id = w.id
            WHERE sp.learn_date = ? AND sp.wrong_cnt > 0
        """, (today,))
        return c.fetchall()

    def get_all_word_list(self):
        c = self.conn.cursor()
        c.execute("""
            SELECT w.word, w.trans, sp.wrong_cnt
            FROM words w
            LEFT JOIN study_plan sp ON w.id=sp.word_id
            ORDER BY w.word
        """)
        return c.fetchall()

    def get_error_word_list(self):
        c = self.conn.cursor()
        c.execute("""
            SELECT w.word, w.trans, sp.wrong_cnt
            FROM study_plan sp
            JOIN words w ON sp.word_id = w.id
            WHERE sp.wrong_cnt > 0
            ORDER BY w.word
        """)
        return c.fetchall()

    # 新增：单词模糊搜索（词库查询功能）
    def search_word(self, keyword: str):
        kw = f"%{keyword.strip()}%"
        c = self.conn.cursor()
        c.execute("""
            SELECT w.word, w.trans, sp.wrong_cnt
            FROM words w
            LEFT JOIN study_plan sp ON w.id=sp.word_id
            WHERE w.word LIKE ? OR w.trans LIKE ?
            ORDER BY w.word
        """, (kw, kw))
        return c.fetchall()

    # 新增：获取艾宾浩斯各阶段统计
    def get_ebb_stage_stat(self):
        c = self.conn.cursor()
        c.execute("""
            SELECT stage, COUNT(*) as cnt
            FROM study_plan
            GROUP BY stage
            ORDER BY stage
        """)
        return c.fetchall()

    def inc_wrong(self, plan_id: int):
        c = self.conn.cursor()
        c.execute("UPDATE study_plan SET wrong_cnt = wrong_cnt + 1 WHERE id=?", (plan_id,))
        self.conn.commit()

    def inc_peek(self, plan_id: int):
        c = self.conn.cursor()
        c.execute("UPDATE study_plan SET peek_cnt = peek_cnt + 1 WHERE id=?", (plan_id,))
        self.conn.commit()

    def set_correct(self, plan_id: int, EBBINGHAUS):
        c = self.conn.cursor()
        row = c.execute("SELECT stage FROM study_plan WHERE id=?", (plan_id,)).fetchone()
        if not row:
            return
        st = row[0]
        next_st = st + 1
        if next_st >= len(EBBINGHAUS):
            days = 9999
        else:
            days = EBBINGHAUS[next_st]
        next_date = datetime.date.today() + datetime.timedelta(days=days)
        c.execute("UPDATE study_plan SET stage=?, next_review=? WHERE id=?", (next_st, str(next_date), plan_id))
        self.conn.commit()

    # ========== 新增：清空全部数据（恢复出厂用） ==========
    def clear_all_data(self):
        c = self.conn.cursor()
        c.execute("DELETE FROM study_plan")
        c.execute("DELETE FROM words")
        self.conn.commit()


import base64
# ===================== 工具函数：词云生成【修复Flet图片显示bug】 =====================
def gen_wordcloud_img(word_list: list, width=600, height=320):
    print(f"[词云调试] 输入单词列表 = {word_list}")
    if not word_list:
        print("[词云调试] 单词列表为空")
        return None
    words_only = [w for w, _, _ in word_list]
    text = " ".join(words_only)
    print(f"[词云调试] 拼接文本 = {text}")

    wc = WordCloud(
        background_color="white",
        width=width,
        height=height,
        contour_width=1,
        contour_color="#4488dd",
        collocations=False,
        prefer_horizontal=0.9,
        min_font_size=8
    )
    wc.generate(text)
    buf = BytesIO()
    wc.to_image().save(buf, format="PNG")
    buf.seek(0)

    # ✅ 核心修复：转base64，使用src_base64，而不是src=buf
    b64_data = base64.b64encode(buf.getvalue()).decode("utf-8")
    return ft.Image(src_base64=b64_data, width=width, height=height, fit=ft.ImageFit.CONTAIN)



# ===================== Flet页面逻辑 =====================
def main(page: ft.Page):
    page.title = "艾宾浩斯背单词"
    page.scroll = ft.ScrollMode.AUTO
    page.padding = 16
    db = WordDB()

    word_list = []
    cur_idx = 0
    # ========== 全局背诵配置【扩展后】 ==========
    setting = {
        "max_count": 999,
        "initial": "",
        "root_filter": "",  # 词根筛选
        "random": False,
        "ebbinghaus_str": "1,2,4,7,15,30",
        "study_mode": "en2cn"  # en2cn英译中 / cn2en中译英
    }
    # 黑夜模式标记
    dark_mode = False

    # 语音朗读函数（Web Speech API，本地发音，无需第三方key）
    def speak_word(text):
        page.run_javascript(f"""
            const utter = new SpeechSynthesisUtterance(`{text}`);
            utter.lang = 'en-US';
            speechSynthesis.speak(utter);
        """)

    # ===================== 修改【词库弹窗】：增加搜索查询框 =====================
    def open_dict_dialog(e):
        lv = ft.ListView(expand=True, spacing=4)
        source_sel = ft.Dropdown(
            label="词库选择",
            options=[
                ft.DropdownOption("all", "全部单词库"),
                ft.DropdownOption("error", "错题库")
            ],
            value="all"
        )
        # ✅ 新增搜索框
        tf_search = ft.TextField(label="🔍 查询单词/释义（模糊匹配）", width=360)

        def refresh_dict_list(ev=None):
            lv.controls.clear()
            kw = tf_search.value.strip()
            if kw:
                data = db.search_word(kw)
            else:
                data = db.get_all_word_list() if source_sel.value == "all" else db.get_error_word_list()
            for w, t, wc in data:
                lv.controls.append(ft.Text(f"{w}｜{t}｜答错:{wc}"))
            page.update()

        source_sel.on_change = refresh_dict_list
        tf_search.on_change = refresh_dict_list
        refresh_dict_list(None)

        def export_excel(e):
            kw = tf_search.value.strip()
            if kw:
                data = db.search_word(kw)
            else:
                data = db.get_all_word_list() if source_sel.value == "all" else db.get_error_word_list()
            df = pd.DataFrame(data, columns=["单词", "释义", "答错次数"])
            df.to_excel("单词导出.xlsx", index=False)
            page.add(ft.Text("✅ 已导出至【单词导出.xlsx】", color=ft.Colors.GREEN))
            page.update()

        dlg = ft.AlertDialog(
            title=ft.Text("📚 词库"),
            content=ft.Column([
                ft.Row([source_sel, tf_search]),
                ft.Container(lv, width=550, height=360),
                ft.ElevatedButton("📤导出当前词库Excel", on_click=export_excel)
            ]),
            actions=[ft.TextButton("关闭", on_click=lambda e: page.close(dlg))]
        )
        page.open(dlg)

    # ===================== ✅ 新增【统计弹窗】艾宾浩斯统计 + 错题词云 =====================
    def open_stat_dialog(e):
        # 艾宾浩斯阶段统计
        stat_data = db.get_ebb_stage_stat()
        stat_text = ft.Text("📊 艾宾浩斯各阶段单词统计\n", size=16, weight=ft.FontWeight.BOLD)
        stat_lines = []
        for stage, cnt in stat_data:
            stat_lines.append(f"阶段{stage}：{cnt}个单词")
        stat_view = ft.Text("\n".join(stat_lines) if stat_lines else "暂无学习数据")

        # 错题词云
        error_words = db.get_error_word_list()
        wc_img = gen_wordcloud_img(error_words, width=520, height=260)
        wc_container = ft.Container(
            wc_img if wc_img else ft.Text("暂无错题，无法生成词云", color=ft.Colors.GREY),
            alignment=ft.alignment.center
        )

        dlg = ft.AlertDialog(
            title=ft.Text("📈 学习统计 & 错题词云"),
            content=ft.Column([
                stat_text, stat_view,
                ft.Divider(),
                ft.Text("☁ 历史错题词云", size=14, weight=ft.FontWeight.BOLD),
                wc_container
            ], spacing=10),
            actions=[ft.TextButton("关闭", on_click=lambda e: page.close(dlg))]
        )
        page.open(dlg)

    # ========== 新增：当日词云弹窗（学习页并列按钮） ==========
    def open_today_wordcloud(e):
        today_words = db.get_today_plan()
        word_list_raw = [(w, t, wc) for _, _, w, t, _, wc, _ in today_words]
        wc_img = gen_wordcloud_img(word_list_raw, width=560, height=300)
        dlg = ft.AlertDialog(
            title=ft.Text("☁ 今日词云"),
            content=ft.Container(
                wc_img if wc_img else ft.Text("今日暂无待复习单词", color=ft.Colors.GREY),
                alignment=ft.alignment.center
            ),
            actions=[ft.TextButton("关闭", on_click=lambda e: page.close(dlg))]
        )
        page.open(dlg)

    # ========== 新增：恢复出厂设置确认弹窗 ==========
    def reset_factory(e):
        def confirm_reset(ev):
            # 清空数据库
            db.clear_all_data()
            # 重置配置到出厂默认
            setting["max_count"] = 999
            setting["initial"] = ""
            setting["root_filter"] = ""
            setting["random"] = False
            setting["ebbinghaus_str"] = "1,2,4,7,15,30"
            setting["study_mode"] = "en2cn"
            # 清空当前背诵列表
            nonlocal word_list, cur_idx
            word_list = []
            cur_idx = 0
            study_panel.visible = False
            page.close(dlg_confirm)
            page.add(ft.Text("🗑 已恢复出厂设置！所有单词和学习记录清空", color=ft.Colors.RED))
            page.update()

        dlg_confirm = ft.AlertDialog(
            title=ft.Text("⚠ 恢复出厂设置"),
            content=ft.Text("此操作会**删除所有单词、错题、学习进度**，无法恢复！确定继续吗？", color=ft.Colors.RED),
            actions=[
                ft.TextButton("取消", on_click=lambda ev: page.close(dlg_confirm)),
                ft.ElevatedButton("确认清空", color=ft.Colors.RED, on_click=confirm_reset)
            ]
        )
        page.open(dlg_confirm)

    # ===================== 设置弹窗【修复OutlinedButton颜色】 =====================
    def open_setting_dialog(e):
        tf_max = ft.TextField(
            label="单次最大背诵数量（留空=不限）",
            width=340,
            value="" if setting["max_count"] == 999 else str(setting["max_count"])
        )
        tf_initial = ft.TextField(
            label="首字母筛选（多字母逗号分隔，例 a,b）",
            width=340,
            value=setting["initial"]
        )
        tf_root = ft.TextField(
            label="词根筛选（逗号分隔，包含即匹配，例 vis,port）",
            width=340,
            value=setting["root_filter"]
        )
        tf_ebb = ft.TextField(
            label="自定义艾宾浩斯间隔（逗号分隔数字 默认1,2,4,7,15,30）",
            width=340,
            value=setting["ebbinghaus_str"]
        )
        cb_random = ft.Checkbox(
            label="✅ 开启随机顺序",
            value=setting["random"]
        )
        dd_mode = ft.Dropdown(
            label="背诵模式",
            options=[
                ft.DropdownOption("en2cn", "英译中"),
                ft.DropdownOption("cn2en", "中译英")
            ],
            value=setting["study_mode"],
            width=340
        )

        def save_setting(ev):
            # 单次上限
            try:
                num_raw = tf_max.value.strip()
                num = int(num_raw)
                setting["max_count"] = num if num > 0 else 999
            except (ValueError, AttributeError):
                setting["max_count"] = 999
            # 首字母
            setting["initial"] = tf_initial.value.strip().lower() if tf_initial.value else ""
            # 词根
            setting["root_filter"] = tf_root.value.strip().lower() if tf_root.value else ""
            # 艾宾浩斯
            setting["ebbinghaus_str"] = tf_ebb.value.strip()
            # 随机开关
            setting["random"] = cb_random.value
            # 背诵模式
            setting["study_mode"] = dd_mode.value
            page.close(dlg)

        dlg = ft.AlertDialog(
            title=ft.Text("⚙ 背诵设置"),
            content=ft.Column([
                tf_max, tf_initial, tf_root, tf_ebb, cb_random, dd_mode,
                ft.Text("💡词根筛选：单词包含指定词根即命中；切换模式后题干、输入提示自动互换", size=12,
                        color=ft.Colors.GREY)
            ], spacing=10),
            actions=[
                ft.TextButton("保存", on_click=save_setting),
                ft.TextButton("关闭", on_click=lambda e: page.close(dlg)),
                # ========== 修复点：去掉color=，改用style设置红色文字 ==========
                ft.OutlinedButton(
                    "🗑恢复出厂设置",
                    style=ft.ButtonStyle(color=ft.Colors.RED),
                    on_click=reset_factory
                )
            ]
        )
        page.open(dlg)

    # 默写面板控件
    ui_word = ft.Text("", size=34, weight=ft.FontWeight.BOLD, text_align=ft.TextAlign.CENTER)
    ui_stat = ft.Text("", size=16, color=ft.Colors.GREY_600, text_align=ft.TextAlign.CENTER)
    input_ans = ft.TextField(label="", expand=True)
    ui_trans = ft.Text("", size=24, color=ft.Colors.GREEN_700, visible=False, text_align=ft.TextAlign.CENTER)
    ui_result_tip = ft.Text("", size=18, text_align=ft.TextAlign.CENTER)
    btn_speak = ft.IconButton(icon=ft.Icons.VOLUME_UP, tooltip="朗读单词", on_click=lambda e: speak_word(ui_word.value))

    study_panel = ft.Column(
        [
            ft.Row([ui_word, btn_speak], alignment=ft.MainAxisAlignment.CENTER),
            ui_stat, ft.Divider(height=10),
            input_ans, ui_result_tip, ui_trans,
            ft.Row(
                [
                    ft.ElevatedButton("📝 提交答案", on_click=lambda e: handle_submit()),
                    ft.OutlinedButton("👁 查看答案", on_click=lambda e: handle_peek())
                ],
                alignment=ft.MainAxisAlignment.CENTER, spacing=12
            )
        ],
        spacing=16, visible=False
    )

    ta_import = ft.TextField(
        label="文本批量导入（一行一个：单词,释义）",
        multiline=True, min_lines=5, expand=True
    )

    def do_import(e):
        raw = ta_import.value.strip()
        if not raw:
            page.add(ft.Text("⚠请填写单词", color=ft.Colors.RED))
            page.update()
            return
        rows = []
        for line in raw.splitlines():
            sp = line.split(",", 1)
            if len(sp) == 2:
                rows.append([sp[0].strip(), sp[1].strip()])
        if rows:
            db.batch_import(rows)
            ta_import.value = ""
            page.add(ft.Text(f"✅导入成功 {len(rows)} 个单词", color=ft.Colors.GREEN))
        else:
            page.add(ft.Text("⚠格式错误！每行：单词,释义", color=ft.Colors.RED))
        page.update()

    import_panel = ft.Column([
        ta_import,
        ft.ElevatedButton("📥文本导入", on_click=do_import),
        ft.Divider(),
        ft.ElevatedButton("📂 选择Excel导入", icon=ft.Icons.FILE_OPEN,
                          on_click=lambda e: file_picker.pick_files(allowed_extensions=["xlsx", "xls"])),
        ft.Text("Excel要求：表头必须包含【单词】、【释义】列，程序自动跳过表头，只读取数据行",
                size=12, color=ft.Colors.GREY)
    ])

    # Excel导入
    file_picker = ft.FilePicker(on_result=lambda e: excel_import_handler(e, page, db))
    page.overlay.append(file_picker)

    def excel_import_handler(e: ft.FilePickerResultEvent, page: ft.Page, db: WordDB):
        if not e.files:
            return
        file_path = e.files[0].path
        try:
            df = pd.read_excel(file_path)
            df.columns = [c.strip() for c in df.columns]
            word_col, trans_col = None, None
            for col in df.columns:
                if col.lower() in ("word", "单词"):
                    word_col = col
                if col.lower() in ("trans", "释义", "翻译"):
                    trans_col = col
            if not word_col or not trans_col:
                page.add(ft.Text("❌ Excel必须包含【单词】、【释义】两列表头！", color=ft.Colors.RED))
                page.update()
                return
            valid_rows = []
            for _, row in df.iterrows():
                w = str(row[word_col]).strip()
                t = str(row[trans_col]).strip()
                if w and t:
                    valid_rows.append([w, t])
            if valid_rows:
                db.batch_import(valid_rows)
                page.add(ft.Text(f"✅ Excel导入成功 {len(valid_rows)} 个单词", color=ft.Colors.GREEN))
            else:
                page.add(ft.Text("⚠ Excel内没有有效单词数据", color=ft.Colors.AMBER))
        except Exception as ex:
            page.add(ft.Text(f"❌ Excel读取失败：{str(ex)}", color=ft.Colors.RED))
        page.update()

    # ===================== 加载单词：新增词根筛选【修复单次上限】 =====================
    def load_words(error_only: bool = False):
        nonlocal word_list, cur_idx
        raw_list = db.get_today_errors() if error_only else db.get_today_plan()

        # 1.首字母筛选
        if setting["initial"]:
            init_list = [i.strip() for i in setting["initial"].split(",")]
            raw_list = [item for item in raw_list if item[2][0].lower() in init_list]
        # 2.词根筛选（单词包含词根）
        if setting["root_filter"]:
            root_list = [r.strip().lower() for r in setting["root_filter"].split(",") if r.strip()]
            raw_list = [item for item in raw_list if any(r in item[2].lower() for r in root_list)]
        # 3.随机打乱
        if setting["random"]:
            random.shuffle(raw_list)
        # ✅【修复】强制截取最大背诵数量
        raw_list = raw_list[:setting["max_count"]]

        word_list = raw_list
        cur_idx = 0
        if not word_list:
            study_panel.visible = False
            page.add(ft.Text("🎉 暂无单词（检查筛选条件）", size=20, color=ft.Colors.GREEN))
            page.update()
            return
        show_one()
        study_panel.visible = True
        page.update()

    def show_one():
        nonlocal cur_idx
        if cur_idx >= len(word_list):
            study_panel.visible = False
            page.add(ft.Text("✅ 本轮全部完成！", size=22, color=ft.Colors.BLUE))
            page.update()
            return
        pid, wid, w, t, st, wc, pc = word_list[cur_idx]
        # 根据模式切换题干&提示
        if setting["study_mode"] == "en2cn":
            ui_word.value = w
            ui_trans.value = t
            input_ans.label = "请输入中文释义"
        else:
            ui_word.value = t
            ui_trans.value = w
            input_ans.label = "请输入英文单词"
        ui_trans.visible = False
        input_ans.value = ""
        ui_result_tip.value = ""
        ui_stat.value = f"答错次数：{wc}｜查看答案次数：{pc}"
        page.update()

    def handle_submit():
        nonlocal cur_idx
        pid, wid, w, t, st, wc, pc = word_list[cur_idx]
        user_ans = input_ans.value.strip()
        if not user_ans:
            ui_result_tip.value = "⚠请输入答案"
            ui_result_tip.color = ft.Colors.RED
            page.update()
            return
        # 判断标准答案
        if setting["study_mode"] == "en2cn":
            target = t.strip()
        else:
            target = w.strip()
        if user_ans == target:
            ui_result_tip.value = "✅ 回答正确！"
            ui_result_tip.color = ft.Colors.GREEN
            # 解析自定义艾宾浩斯数组
            try:
                ebb = [int(x.strip()) for x in setting["ebbinghaus_str"].split(",") if x.strip()]
                if len(ebb) == 0:
                    ebb = [1, 2, 4, 7, 15, 30]
            except:
                ebb = [1, 2, 4, 7, 15, 30]
            db.set_correct(pid, ebb)
            cur_idx += 1
        else:
            ui_result_tip.value = f"❌ 错误！正确：{target}"
            ui_result_tip.color = ft.Colors.RED
            db.inc_wrong(pid)
            word_list[cur_idx] = list(word_list[cur_idx])
            word_list[cur_idx][5] += 1
            word_list[cur_idx] = tuple(word_list[cur_idx])
            cur_idx += 1
        page.update()
        import time
        time.sleep(1.2)
        show_one()

    def handle_peek():
        nonlocal cur_idx
        pid = word_list[cur_idx][0]
        db.inc_peek(pid)
        word_list[cur_idx] = list(word_list[cur_idx])
        word_list[cur_idx][6] += 1
        word_list[cur_idx] = tuple(word_list[cur_idx])
        ui_trans.visible = True
        ui_stat.value = f"答错次数：{word_list[cur_idx][5]}｜查看答案次数：{word_list[cur_idx][6]}"
        page.update()

    # 黑夜模式切换
    def toggle_dark(e):
        nonlocal dark_mode
        dark_mode = not dark_mode
        page.theme_mode = ft.ThemeMode.DARK if dark_mode else ft.ThemeMode.LIGHT
        page.update()

    content_area = ft.Stack([
        ft.Column([
            # ✅【学习页】今日计划 + 当日词云 并列
            ft.Row([
                ft.ElevatedButton("📖今日学习计划", on_click=lambda e: load_words(False)),
                ft.ElevatedButton("☁当日词云", on_click=open_today_wordcloud),
                ft.ElevatedButton("🔁复习今日错题", on_click=lambda e: load_words(True)),
            ]),
            study_panel
        ]),
        import_panel
    ])

    def switch_tab(e, target):
        if target == "study":
            content_area.controls[0].visible = True
            import_panel.visible = False
            btn_study.style = ft.ButtonStyle(bgcolor=ft.Colors.BLUE_100)
            btn_import.style = ft.ButtonStyle()
        else:
            content_area.controls[0].visible = False
            import_panel.visible = True
            btn_import.style = ft.ButtonStyle(bgcolor=ft.Colors.BLUE_100)
            btn_study.style = ft.ButtonStyle()
        page.update()

    # ===================== ✅ 顶部栏改造：学习、导入改为图标，新增统计图标 =====================
    btn_study = ft.IconButton(icon=ft.Icons.SCHOOL, tooltip="学习", on_click=lambda e: switch_tab(e, "study"))
    btn_import = ft.IconButton(icon=ft.Icons.UPLOAD_FILE, tooltip="导入单词",
                               on_click=lambda e: switch_tab(e, "import"))
    btn_stat = ft.IconButton(icon=ft.Icons.BAR_CHART, tooltip="学习统计&错题词云", on_click=open_stat_dialog)
    btn_dict = ft.IconButton(icon=ft.Icons.LIBRARY_BOOKS, tooltip="词库", on_click=open_dict_dialog)
    btn_setting = ft.IconButton(icon=ft.Icons.SETTINGS, tooltip="设置", on_click=open_setting_dialog)
    btn_dark = ft.IconButton(icon=ft.Icons.DARK_MODE, tooltip="黑夜/浅色切换", on_click=toggle_dark)

    top_bar = ft.Row(
        [btn_study, btn_import, btn_stat, btn_dict, btn_setting, btn_dark],
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        spacing=4
    )

    page.add(top_bar, ft.Divider(), content_area)
    switch_tab(None, "study")


if __name__ == "__main__":
    ft.app(target=main)
