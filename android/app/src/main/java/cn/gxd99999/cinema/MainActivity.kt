package cn.gxd99999.cinema

import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.recyclerview.widget.GridLayoutManager
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import cn.gxd99999.cinema.data.AuthRequiredException
import cn.gxd99999.cinema.data.CinemaApi
import cn.gxd99999.cinema.data.ContinueItem
import cn.gxd99999.cinema.data.LibraryInfo
import cn.gxd99999.cinema.data.MediaItemSummary
import cn.gxd99999.cinema.data.Prefs
import cn.gxd99999.cinema.ui.ContinueAdapter
import cn.gxd99999.cinema.ui.MediaGridAdapter
import cn.gxd99999.cinema.ui.TimeFmt
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private val io = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())

    private var tvMode: Boolean = false
    private var activeLib: String = "all"
    private var searchQuery: String = ""
    private var libraries: List<LibraryInfo> = emptyList()
    private var continueList: List<ContinueItem> = emptyList()
    private var mediaList: List<MediaItemSummary> = emptyList()

    private lateinit var gridAdapter: MediaGridAdapter
    private var continueAdapter: ContinueAdapter? = null

    private var searchRunnable: Runnable? = null
    private var loginDialogShowing: Boolean = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        tvMode = Prefs.isTvMode(this)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        if (tvMode) {
            setContentView(R.layout.activity_main_tv)
            setupTvUi()
        } else {
            setContentView(R.layout.activity_main_phone)
            val root = findViewById<View>(R.id.root_main_phone)
            ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
                val bars = insets.getInsets(
                    WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
                )
                v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
            setupPhoneUi()
        }
    }

    override fun onResume() {
        super.onResume()
        if (Prefs.getAuthToken(this).isBlank()) {
            showLoginDialog()
        } else {
            loadAllData()
        }
    }

    private fun setupPhoneUi() {
        val swipe = findViewById<SwipeRefreshLayout>(R.id.swipe_refresh)
        swipe.setColorSchemeColors(Color.parseColor("#E5A93C"))
        swipe.setProgressBackgroundColorSchemeColor(Color.parseColor("#181E2C"))
        swipe.setOnRefreshListener { loadAllData() }

        val rvCont = findViewById<RecyclerView>(R.id.rv_phone_continue)
        rvCont.layoutManager = LinearLayoutManager(this, LinearLayoutManager.HORIZONTAL, false)
        continueAdapter = ContinueAdapter { openPlayerDirect(it.itemId, it.fileId) }
        rvCont.adapter = continueAdapter

        val rvGrid = findViewById<RecyclerView>(R.id.rv_phone_grid)
        rvGrid.layoutManager = GridLayoutManager(this, 2)
        gridAdapter = MediaGridAdapter(isTv = false) { openDetail(it.id) }
        rvGrid.adapter = gridAdapter

        findViewById<View>(R.id.btn_phone_net).setOnClickListener { quickToggleNetwork() }
        findViewById<View>(R.id.btn_phone_settings).setOnClickListener { showSettingsDialog() }
        findViewById<View>(R.id.btn_phone_lock).setOnClickListener { onPrivateToggle() }
        findViewById<View>(R.id.tv_phone_error).setOnClickListener { quickToggleNetwork() }
        findViewById<View>(R.id.tab_phone_feed).setOnClickListener {
            startActivity(Intent(this, FeedActivity::class.java))
        }
        findViewById<View>(R.id.tab_phone_comics).setOnClickListener {
            startActivity(Intent(this, ComicShelfActivity::class.java))
        }
        findViewById<View>(R.id.tab_phone_anime).setOnClickListener {
            startActivity(Intent(this, AnimeActivity::class.java))
        }

        val etSearch = findViewById<EditText>(R.id.et_phone_search)
        etSearch.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                searchQuery = s?.toString()?.trim() ?: ""
                searchRunnable?.let { main.removeCallbacks(it) }
                searchRunnable = Runnable { loadItemsOnly() }.also { main.postDelayed(it, 260) }
            }
        })
    }

    private fun setupTvUi() {
        val rvGrid = findViewById<RecyclerView>(R.id.rv_tv_grid)
        rvGrid.layoutManager = GridLayoutManager(this, 4)
        gridAdapter = MediaGridAdapter(isTv = true) { openDetail(it.id) }
        rvGrid.adapter = gridAdapter

        val tvAnime = findViewById<TextView>(R.id.tv_nav_anime)
        tvAnime.setOnClickListener { startActivity(Intent(this, AnimeActivity::class.java)) }
        tvAnime.setOnFocusChangeListener { v, hasFocus ->
            (v as TextView).setTextColor(
                if (hasFocus) Color.parseColor("#090B10") else Color.parseColor("#E5A93C")
            )
        }
        val tvNet = findViewById<TextView>(R.id.tv_nav_net)
        tvNet.setOnClickListener { quickToggleNetwork() }
        tvNet.setOnFocusChangeListener { v, hasFocus ->
            (v as TextView).setTextColor(
                if (hasFocus) Color.parseColor("#090B10")
                else if (Prefs.getNetMode(this) == "wan") Color.parseColor("#7DD3FC")
                else Color.parseColor("#E5A93C")
            )
        }
        val tvSettings = findViewById<TextView>(R.id.tv_nav_settings)
        tvSettings.setOnClickListener { showSettingsDialog() }
        tvSettings.setOnFocusChangeListener { v, hasFocus ->
            (v as TextView).setTextColor(
                if (hasFocus) Color.parseColor("#090B10") else Color.parseColor("#F3F4F6")
            )
        }
        findViewById<View>(R.id.tv_error_msg).setOnClickListener { quickToggleNetwork() }
        findViewById<View>(R.id.tv_hero_banner).setOnClickListener {
            continueList.firstOrNull()?.let { openPlayerDirect(it.itemId, it.fileId) }
        }
    }

    private fun loadAllData() {
        if (Prefs.getAuthToken(this).isBlank()) {
            showLoginDialog()
            return
        }
        if (!tvMode) {
            findViewById<SwipeRefreshLayout>(R.id.swipe_refresh)?.isRefreshing = true
        }
        io.execute {
            try {
                // Refresh current user role & permissions silently
                runCatching { CinemaApi.fetchMe(this) }
                val (unlocked, libs) = CinemaApi.getLibraries(this)
                if (!unlocked && Prefs.isPrivateUnlocked()) {
                    Prefs.lockPrivate()
                }
                val cont = CinemaApi.getContinueWatching(this)
                val libParam = resolveLibParam()
                val items = CinemaApi.getItems(this, library = libParam, query = searchQuery)

                main.post {
                    libraries = libs
                    continueList = cont
                    mediaList = items
                    renderAll(null)
                }
            } catch (authEx: AuthRequiredException) {
                main.post {
                    if (!tvMode) findViewById<SwipeRefreshLayout>(R.id.swipe_refresh)?.isRefreshing = false
                    Prefs.clearAuth(this)
                    showLoginDialog(authEx.message)
                }
            } catch (e: Exception) {
                main.post {
                    val curLabel = Prefs.getNetModeLabel(this)
                    val altLabel = if (Prefs.getNetMode(this) == "wan") "内网" else "外网"
                    renderAll("当前「$curLabel」连接失败（${Prefs.getServerUrl(this)}）：${e.message}\n👉 点此一键切换到「$altLabel」，或进入设置修改地址。")
                }
            }
        }
    }

    private fun loadItemsOnly() {
        if (Prefs.getAuthToken(this).isBlank()) return
        io.execute {
            try {
                val items = CinemaApi.getItems(this, library = resolveLibParam(), query = searchQuery)
                main.post {
                    mediaList = items
                    renderGridAndError(null)
                }
            } catch (authEx: AuthRequiredException) {
                main.post {
                    Prefs.clearAuth(this)
                    showLoginDialog(authEx.message)
                }
            } catch (e: Exception) {
                main.post { renderGridAndError("加载失败：${e.message}") }
            }
        }
    }

    private fun resolveLibParam(): String {
        if (activeLib == "all") {
            return if (searchQuery.isNotBlank() && Prefs.isPrivateUnlocked()) "all" else "public"
        }
        return activeLib
    }

    private fun renderAll(errMsg: String?) {
        if (!tvMode) {
            findViewById<SwipeRefreshLayout>(R.id.swipe_refresh)?.isRefreshing = false
            val btnNet = findViewById<TextView>(R.id.btn_phone_net)
            val mode = Prefs.getNetMode(this)
            btnNet.text = when (mode) {
                "wan" -> "🌐 外网"
                "custom" -> "自定义"
                else -> "🏠 内网"
            }
            btnNet.setTextColor(
                if (mode == "wan") Color.parseColor("#7DD3FC") else Color.parseColor("#E5A93C")
            )
            val btnLock = findViewById<TextView>(R.id.btn_phone_lock)
            btnLock.visibility = if (Prefs.canAccessPrivate(this)) View.VISIBLE else View.GONE
            btnLock.text = if (Prefs.isPrivateUnlocked()) "🔓 上锁" else "🔒 私密"
            renderPhoneChips()
            renderPhoneContinue()
        } else {
            val tvNet = findViewById<TextView>(R.id.tv_nav_net)
            val mode = Prefs.getNetMode(this)
            tvNet.text = when (mode) {
                "wan" -> "🌐  外网模式"
                "custom" -> "🌐  自定义"
                else -> "🏠  内网模式"
            }
            renderTvNav()
            renderTvHero()
        }
        renderGridAndError(errMsg)
    }

    private fun renderPhoneChips() {
        val box = findViewById<LinearLayout>(R.id.phone_chips_container)
        box.removeAllViews()
        val entries = mutableListOf("all" to "全部")
        libraries.forEach { lib ->
            val label = (if (lib.isPrivate) "🔒 " else "") + "${lib.label} (${lib.itemCount})"
            entries.add(lib.key to label)
        }
        val d = resources.displayMetrics.density
        entries.forEach { (key, label) ->
            val tv = TextView(this).apply {
                text = label
                textSize = 13f
                setPadding((14 * d).toInt(), (7 * d).toInt(), (14 * d).toInt(), (7 * d).toInt())
                val selected = activeLib == key
                setBackgroundResource(if (selected) R.drawable.bg_btn_gold else R.drawable.bg_btn_dark)
                setTextColor(if (selected) Color.parseColor("#090B10") else Color.parseColor("#E5E7EB"))
                val lp = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                )
                lp.marginEnd = (8 * d).toInt()
                layoutParams = lp
                setOnClickListener {
                    activeLib = key
                    renderPhoneChips()
                    renderPhoneContinue()
                    loadItemsOnly()
                }
            }
            box.addView(tv)
        }
    }

    private fun renderPhoneContinue() {
        val sec = findViewById<View>(R.id.section_phone_continue)
        val show = continueList.isNotEmpty() && activeLib == "all" && searchQuery.isBlank()
        sec.visibility = if (show) View.VISIBLE else View.GONE
        if (show) continueAdapter?.submit(continueList)
    }

    private fun renderTvNav() {
        val box = findViewById<LinearLayout>(R.id.tv_nav_container)
        box.removeAllViews()
        val entries = mutableListOf("all" to "首页")
        libraries.forEach { lib ->
            val prefix = if (lib.isPrivate) "🔒 " else ""
            entries.add(lib.key to "$prefix${lib.label}")
        }
        val d = resources.displayMetrics.density
        entries.forEach { (key, label) ->
            val tv = TextView(this).apply {
                text = label
                textSize = 16f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                gravity = Gravity.CENTER_VERTICAL
                setPadding((14 * d).toInt(), 0, (14 * d).toInt(), 0)
                setBackgroundResource(R.drawable.bg_nav_focusable)
                isFocusable = true
                isSelected = activeLib == key
                setTextColor(if (activeLib == key) Color.parseColor("#F3F4F6") else Color.parseColor("#9AA4B8"))
                val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, (46 * d).toInt())
                lp.bottomMargin = (8 * d).toInt()
                layoutParams = lp
                setOnFocusChangeListener { v, hasFocus ->
                    (v as TextView).setTextColor(
                        when {
                            hasFocus -> Color.parseColor("#090B10")
                            isSelected -> Color.parseColor("#F3F4F6")
                            else -> Color.parseColor("#9AA4B8")
                        }
                    )
                }
                setOnClickListener {
                    activeLib = key
                    renderTvNav()
                    renderTvHero()
                    loadItemsOnly()
                }
            }
            box.addView(tv)
        }
    }

    private fun renderTvHero() {
        val hero = findViewById<View>(R.id.tv_hero_banner)
        val first = continueList.firstOrNull()
        if (first != null && activeLib == "all") {
            hero.visibility = View.VISIBLE
            findViewById<TextView>(R.id.tv_hero_tag).text =
                "继续观看 · 看到 ${TimeFmt.formatSec(first.positionSec)} / ${TimeFmt.formatSec(first.durationSec)}"
            findViewById<TextView>(R.id.tv_hero_title).text =
                if (first.fileCount > 1) "${first.title} · ${first.episodeTitle}" else first.title
            findViewById<TextView>(R.id.tv_hero_sub).text =
                "按遥控器确认键直接从上次位置全屏硬解续播"
        } else {
            hero.visibility = View.GONE
        }
    }

    private fun renderGridAndError(errMsg: String?) {
        val isWide = libraries.find { it.key == activeLib }?.kind == "clip" || activeLib == "fc2" || activeLib == "jaav"
        if (!tvMode) {
            val tvErr = findViewById<TextView>(R.id.tv_phone_error)
            val tvEmpty = findViewById<TextView>(R.id.tv_phone_empty)
            val tvTitle = findViewById<TextView>(R.id.tv_phone_grid_title)
            val rv = findViewById<RecyclerView>(R.id.rv_phone_grid)
            (rv.layoutManager as? GridLayoutManager)?.spanCount = if (isWide) 1 else 2
            tvErr.visibility = if (errMsg != null) View.VISIBLE else View.GONE
            if (errMsg != null) tvErr.text = errMsg
            tvTitle.text = currentSectionTitle()
            gridAdapter.submit(mediaList, wide = isWide)
            tvEmpty.visibility = if (errMsg == null && mediaList.isEmpty()) View.VISIBLE else View.GONE
        } else {
            val tvErr = findViewById<TextView>(R.id.tv_error_msg)
            val tvTitle = findViewById<TextView>(R.id.tv_section_title)
            val rv = findViewById<RecyclerView>(R.id.rv_tv_grid)
            (rv.layoutManager as? GridLayoutManager)?.spanCount = if (isWide) 3 else 4
            tvErr.visibility = if (errMsg != null) View.VISIBLE else View.GONE
            if (errMsg != null) tvErr.text = errMsg
            tvTitle.text = "${currentSectionTitle()}（${mediaList.size}）"
            gridAdapter.submit(mediaList, wide = isWide)
        }
    }

    private fun currentSectionTitle(): String {
        if (searchQuery.isNotBlank()) return "搜索「$searchQuery」"
        if (activeLib == "all") return "全部影片"
        return libraries.find { it.key == activeLib }?.label ?: "媒体库"
    }

    private fun openDetail(itemId: Int) {
        startActivity(Intent(this, DetailActivity::class.java).putExtra("item_id", itemId))
    }

    private fun openPlayerDirect(itemId: Int, fileId: Int) {
        startActivity(
            Intent(this, PlayerActivity::class.java)
                .putExtra("item_id", itemId)
                .putExtra("file_id", fileId)
        )
    }

    // ---------- Multi-User Login Dialog ----------

    private fun showLoginDialog(notice: String? = null) {
        if (loginDialogShowing || isFinishing) return
        loginDialogShowing = true

        val d = resources.displayMetrics.density
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((20 * d).toInt(), (14 * d).toInt(), (20 * d).toInt(), (8 * d).toInt())
        }
        val tvAddr = TextView(this).apply {
            text = "当前服务器（${Prefs.getNetModeLabel(this@MainActivity)}）：${Prefs.getServerUrl(this@MainActivity)}"
            textSize = 12f
            setTextColor(Color.parseColor("#9AA4B8"))
            setPadding(0, 0, 0, (4 * d).toInt())
        }
        val tvEditAddr = TextView(this).apply {
            text = "✏️ 修改内网 / 外网服务器地址"
            textSize = 12f
            setTextColor(Color.parseColor("#E5A93C"))
            setPadding(0, (4 * d).toInt(), 0, (10 * d).toInt())
            isFocusable = true
            setOnClickListener {
                showLanWanUrlDialog(reloadAfterSave = false) {
                    tvAddr.text = "当前服务器（${Prefs.getNetModeLabel(this@MainActivity)}）：${Prefs.getServerUrl(this@MainActivity)}"
                }
            }
        }
        val etUser = EditText(this).apply {
            hint = "用户名（如 vamos）"
            setText(Prefs.getAuthUsername(this@MainActivity))
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            inputType = InputType.TYPE_CLASS_TEXT
        }
        val etPass = EditText(this).apply {
            hint = "密码"
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val tvErr = TextView(this).apply {
            textSize = 12f
            setTextColor(Color.parseColor("#F5B4B4"))
            text = notice ?: ""
            visibility = if (notice.isNullOrBlank()) View.GONE else View.VISIBLE
            setPadding(0, (8 * d).toInt(), 0, 0)
        }
        box.addView(tvAddr)
        box.addView(tvEditAddr)
        box.addView(etUser)
        box.addView(etPass)
        box.addView(tvErr)

        val dlg = AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("登录方隅影院")
            .setView(box)
            .setCancelable(false)
            .setNeutralButton("切换内/外网", null)
            .setPositiveButton("登录", null)
            .create()

        dlg.setOnDismissListener { loginDialogShowing = false }
        dlg.show()

        dlg.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
            Prefs.toggleLanWan(this)
            tvAddr.text = "当前服务器（${Prefs.getNetModeLabel(this)}）：${Prefs.getServerUrl(this)}"
        }
        dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener { btn ->
            val u = etUser.text.toString().trim()
            val p = etPass.text.toString()
            if (u.isEmpty() || p.isEmpty()) {
                tvErr.text = "请输入用户名和密码"
                tvErr.visibility = View.VISIBLE
                return@setOnClickListener
            }
            btn.isEnabled = false
            tvErr.text = "正在登录..."
            tvErr.visibility = View.VISIBLE
            io.execute {
                try {
                    val user = CinemaApi.login(this, u, p)
                    main.post {
                        dlg.dismiss()
                        Toast.makeText(this, "欢迎回来，${user.displayName}", Toast.LENGTH_SHORT).show()
                        loadAllData()
                    }
                } catch (e: Exception) {
                    main.post {
                        btn.isEnabled = true
                        tvErr.text = "登录失败：${e.message}"
                        tvErr.visibility = View.VISIBLE
                    }
                }
            }
        }
    }

    private fun onPrivateToggle() {
        if (!Prefs.canAccessPrivate(this)) {
            Toast.makeText(this, "当前账号无权访问私密片库", Toast.LENGTH_SHORT).show()
            return
        }
        if (Prefs.isPrivateUnlocked()) {
            Prefs.lockPrivate()
            if (activeLib == "fc2" || activeLib == "jaav") activeLib = "all"
            Toast.makeText(this, "已重新锁定私密片库", Toast.LENGTH_SHORT).show()
            loadAllData()
        } else {
            showPinDialog()
        }
    }

    private fun showPinDialog() {
        val input = EditText(this).apply {
            hint = "请输入 PIN 码"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            setPadding(40, 28, 40, 28)
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("解锁私密片库")
            .setView(input)
            .setNegativeButton("取消", null)
            .setPositiveButton("解锁") { _, _ ->
                val pin = input.text.toString().trim()
                if (pin.isNotEmpty()) {
                    io.execute {
                        try {
                            CinemaApi.unlockPrivate(this, pin)
                            main.post {
                                Toast.makeText(this, "私密片库已解锁", Toast.LENGTH_SHORT).show()
                                loadAllData()
                            }
                        } catch (e: Exception) {
                            main.post { Toast.makeText(this, e.message ?: "PIN 错误", Toast.LENGTH_SHORT).show() }
                        }
                    }
                }
            }
            .show()
    }

    private fun quickToggleNetwork() {
        val next = Prefs.toggleLanWan(this)
        val label = if (next == "wan") "外网 (${Prefs.getWanUrl(this)})" else "内网 (${Prefs.getLanUrl(this)})"
        Toast.makeText(this, "已切换至 $label", Toast.LENGTH_SHORT).show()
        loadAllData()
    }

    private fun showSettingsDialog() {
        val mode = Prefs.getNetMode(this)
        val currentUrl = Prefs.getServerUrl(this)
        val uiModeLabel = when (Prefs.getUiMode(this)) {
            "tv" -> "电视遥控器模式"
            "phone" -> "手机触控模式"
            else -> "自动识别（当前：${if (tvMode) "电视" else "手机"}）"
        }
        val wanQLabel = Prefs.qualityLabel(Prefs.getWanQuality(this))
        val dispName = Prefs.getAuthDisplayName(this).ifBlank { "未登录" }

        val actions = mutableListOf<Pair<String, () -> Unit>>()
        actions.add(
            ("🏠 内网直连：${Prefs.getLanUrl(this)}" + if (mode == "lan") "  ✓" else "") to {
                Prefs.setNetMode(this, "lan")
                Toast.makeText(this, "已切换到内网直连（默认原画）", Toast.LENGTH_SHORT).show()
                loadAllData()
            }
        )
        actions.add(
            ("🌐 外网反代：${Prefs.getWanUrl(this)}" + if (mode == "wan") "  ✓" else "") to {
                Prefs.setNetMode(this, "wan")
                Toast.makeText(this, "已切换到外网反代（默认 $wanQLabel 省流）", Toast.LENGTH_SHORT).show()
                loadAllData()
            }
        )
        actions.add("外网默认画质：$wanQLabel（内网始终原画）" to { showWanQualityDialog() })
        actions.add(
            "✏️ 修改内网 / 外网服务器地址" to { showLanWanUrlDialog(reloadAfterSave = true) }
        )
        actions.add(
            ("自定义临时地址（当前：$currentUrl）") to { showCustomUrlDialog() }
        )
        actions.add("界面模式：$uiModeLabel" to { showUiModeDialog() })
        if (Prefs.canAccessPrivate(this)) {
            actions.add(
                (if (Prefs.isPrivateUnlocked()) "🔒 重新锁定私密片库" else "🔑 解锁私密片库 (PIN)") to { onPrivateToggle() }
            )
        }
        if (Prefs.isAdmin(this)) {
            actions.add(
                "↻ 触发服务器增量扫描" to {
                    io.execute {
                        runCatching { CinemaApi.triggerScan(this) }
                        main.post { Toast.makeText(this, "已通知服务器增量扫描媒体库", Toast.LENGTH_SHORT).show() }
                    }
                }
            )
        }
        actions.add(
            "👤 退出当前账号（$dispName）" to {
                io.execute {
                    CinemaApi.logout(this)
                    main.post {
                        Toast.makeText(this, "已退出登录", Toast.LENGTH_SHORT).show()
                        showLoginDialog()
                    }
                }
            }
        )

        val labels = actions.map { it.first }.toTypedArray()
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("方隅影院 · 设置（$dispName）")
            .setItems(labels) { _, which -> actions[which].second.invoke() }
            .setNegativeButton("关闭", null)
            .show()
    }

    private fun showWanQualityDialog() {
        val cur = Prefs.getWanQuality(this)
        val keys = arrayOf("720p", "480p", "360p", "original")
        val labels = arrayOf(
            "720P 省流（约 1.2~1.8 Mbps，推荐）" + if (cur == "720p") "  ✓" else "",
            "480P 极速（约 0.5~0.9 Mbps，小带宽稳播）" + if (cur == "480p") "  ✓" else "",
            "360P 流畅（约 0.3~0.5 Mbps，极省流）" + if (cur == "360p") "  ✓" else "",
            "原画直连（不降画质，适合高带宽）" + if (cur == "original") "  ✓" else ""
        )
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("选择外网默认画质")
            .setItems(labels) { _, idx ->
                Prefs.setWanQuality(this, keys[idx])
                Toast.makeText(this, "外网默认画质已设为 ${Prefs.qualityLabel(keys[idx])}", Toast.LENGTH_SHORT).show()
            }
            .show()
    }

    private fun showLanWanUrlDialog(reloadAfterSave: Boolean = true, onSaved: (() -> Unit)? = null) {
        val d = resources.displayMetrics.density
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((20 * d).toInt(), (14 * d).toInt(), (20 * d).toInt(), (6 * d).toInt())
        }
        val tvLanLabel = TextView(this).apply {
            text = "🏠 内网直连地址（默认原画）"
            textSize = 12f
            setTextColor(Color.parseColor("#E5A93C"))
        }
        val etLan = EditText(this).apply {
            setText(Prefs.getLanUrl(this@MainActivity))
            hint = Prefs.DEFAULT_LAN_URL
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        }
        val tvWanLabel = TextView(this).apply {
            text = "🌐 外网反代地址（默认省流）"
            textSize = 12f
            setTextColor(Color.parseColor("#7DD3FC"))
            setPadding(0, (12 * d).toInt(), 0, 0)
        }
        val etWan = EditText(this).apply {
            setText(Prefs.getWanUrl(this@MainActivity))
            hint = Prefs.DEFAULT_WAN_URL
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        }
        val tvHint = TextView(this).apply {
            text = "支持直接填 IP:端口（如 192.168.100.4:8095）或完整 http(s):// 地址，顶部内/外网按钮将按此地址切换。"
            textSize = 11f
            setTextColor(Color.parseColor("#9AA4B8"))
            setPadding(0, (8 * d).toInt(), 0, 0)
        }
        box.addView(tvLanLabel)
        box.addView(etLan)
        box.addView(tvWanLabel)
        box.addView(etWan)
        box.addView(tvHint)

        val dlg = AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("修改内网 / 外网服务器地址")
            .setView(box)
            .setNegativeButton("取消", null)
            .setNeutralButton("恢复默认", null)
            .setPositiveButton("保存") { _, _ ->
                val lan = etLan.text.toString().trim()
                val wan = etWan.text.toString().trim()
                if (lan.isNotEmpty()) Prefs.setLanUrl(this, lan)
                if (wan.isNotEmpty()) Prefs.setWanUrl(this, wan)
                if (Prefs.getNetMode(this) == "custom") {
                    Prefs.setNetMode(this, "lan")
                }
                Toast.makeText(
                    this,
                    "已保存 · 当前（${Prefs.getNetModeLabel(this)}）：${Prefs.getServerUrl(this)}",
                    Toast.LENGTH_SHORT
                ).show()
                onSaved?.invoke()
                if (reloadAfterSave) loadAllData()
            }
            .create()

        dlg.show()
        dlg.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
            Prefs.resetLanWanDefaults(this)
            etLan.setText(Prefs.DEFAULT_LAN_URL)
            etWan.setText(Prefs.DEFAULT_WAN_URL)
            Toast.makeText(this, "已填入默认地址，点「保存」生效", Toast.LENGTH_SHORT).show()
        }
    }

    private fun showCustomUrlDialog() {
        val input = EditText(this).apply {
            setText(Prefs.getServerUrl(this@MainActivity))
            hint = "https://video.gxd99999.cn"
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            setPadding(40, 28, 40, 28)
        }
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("自定义服务器地址")
            .setView(input)
            .setNegativeButton("取消", null)
            .setPositiveButton("保存并连接") { _, _ ->
                val url = input.text.toString().trim()
                if (url.isNotEmpty()) {
                    Prefs.setCustomUrl(this, url)
                    loadAllData()
                }
            }
            .show()
    }

    private fun showUiModeDialog() {
        val modes = arrayOf("自动识别（推荐）", "手机触控模式", "电视遥控器模式")
        val keys = arrayOf("auto", "phone", "tv")
        AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
            .setTitle("选择界面模式")
            .setItems(modes) { _, idx ->
                Prefs.setUiMode(this, keys[idx])
                recreate()
            }
            .show()
    }
}
