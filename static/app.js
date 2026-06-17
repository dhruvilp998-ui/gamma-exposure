// ==========================================================================
// Gamma Exposure (GEX) Terminal - Frontend Core Controller
// ==========================================================================

let activeSymbol = "NIFTY";
let activeChartTab = "tab-gex-curve";
let dataPollInterval = null;

// Initialize on page load
document.addEventListener("DOMContentLoaded", () => {
    // Initial fetch
    refreshDashboard();
    
    // Set up periodic polling (every 5 seconds)
    dataPollInterval = setInterval(refreshDashboard, 5000);
});

// Switch Symbol handler
function switchSymbol(symbol) {
    if (activeSymbol === symbol) return;
    
    activeSymbol = symbol;
    
    // Update button states
    document.getElementById("btn-nifty").classList.toggle("active", symbol === "NIFTY");
    document.getElementById("btn-banknifty").classList.toggle("active", symbol === "BANKNIFTY");
    
    // Fast refresh
    refreshDashboard();
}

// Chart tab switcher
function switchChartTab(tabId) {
    activeChartTab = tabId;
    
    // Toggle tab buttons active states
    const buttons = document.querySelectorAll(".tab-btn");
    buttons.forEach(btn => {
        const onclickAttr = btn.getAttribute("onclick");
        if (onclickAttr && onclickAttr.includes(tabId)) {
            btn.classList.add("active");
        } else {
            btn.classList.remove("active");
        }
    });
    
    // Toggle content visibility
    const wrappers = document.querySelectorAll(".chart-wrapper");
    wrappers.forEach(wrap => {
        wrap.classList.toggle("active", wrap.id === tabId);
    });
    
    // Force relayout of Plotly chart in case size changed
    setTimeout(() => {
        let chartDivId = "";
        if (tabId === "tab-gex-curve") chartDivId = "chart-gex-curve-plotly";
        else if (tabId === "tab-oi-heatmap") chartDivId = "chart-oi-plotly";
        else if (tabId === "tab-timeline") chartDivId = "chart-timeline-plotly";
        
        const chartDiv = document.getElementById(chartDivId);
        if (chartDiv && chartDiv.layout) {
            Plotly.Plots.resize(chartDiv);
        }
    }, 100);
}

// Format currency standard (crores / millions)
function formatGEXValue(val) {
    // Convert to crores (1 Cr = 10,000,000 INR)
    const cr = val / 10000000;
    return `${cr >= 0 ? '+' : ''}${cr.toFixed(2)} Cr`;
}

// Core refresh handler
async function refreshDashboard() {
    try {
        // Fetch live stats & signals & option chain
        const response = await fetch(`/api/data?symbol=${activeSymbol}`);
        const data = await response.json();
        
        if (data.status === "error") {
            console.error("API error:", data.message);
            return;
        }
        
        updateSystemHeader(data.is_simulation, data.timestamp);
        updateKeyMetrics(data.gex_summary);
        updateSignalPanel(data.signal_summary);
        updateOptionChainTable(data.gex_summary.strikes_data, data.gex_summary.spot_price);
        
        // If snapshot container is visible, load snapshot data as well
        const snapContainer = document.getElementById('snapshot-container');
        if (snapContainer && snapContainer.style.display !== 'none') {
            loadSnapshotData();
        }
        
        // Fetch and draw chart structures
        const chartResponse = await fetch(`/api/chart_data?symbol=${activeSymbol}`);
        const chartData = await chartResponse.json();
        
        drawGEXCurve(chartData.gex_curve);
        drawOIProfile(chartData.oi_profile);
        drawTimeline(chartData.timeline);
        
    } catch (err) {
        console.error("Failed to poll dashboard data:", err);
    }
}

// Header labels
function updateSystemHeader(isSimulated, timestamp) {
    const badge = document.getElementById("mode-badge");
    const pulse = document.getElementById("mode-pulse");
    const text = document.getElementById("mode-text");
    
    if (isSimulated) {
        badge.className = "status-badge";
        pulse.className = "pulse-indicator yellow";
        text.innerText = "SIMULATION MODE";
    } else {
        badge.className = "status-badge live";
        pulse.className = "pulse-indicator green";
        text.innerText = "LIVE DATA";
    }
    
    // Update timestamp
    const now = new Date(timestamp);
    const timeStr = now.toTimeString().split(' ')[0];
    document.getElementById("update-time").innerHTML = `<i class="fa-regular fa-clock"></i> Last Update: ${timeStr}`;
}

// Key metrics boxes
function updateKeyMetrics(gex) {
    document.getElementById("spot-price").innerText = gex.spot_price.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    document.getElementById("flip-level").innerText = gex.gamma_flip_level.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    
    // Color code Flip Level relative to spot
    const flipEl = document.getElementById("flip-level");
    if (gex.spot_price >= gex.gamma_flip_level) {
        flipEl.className = "metric-value green-text";
    } else {
        flipEl.className = "metric-value red-text";
    }
    
    const netGexEl = document.getElementById("net-gex");
    netGexEl.innerText = formatGEXValue(gex.net_gex);
    if (gex.net_gex >= 0) {
        netGexEl.className = "metric-value green-text";
    } else {
        netGexEl.className = "metric-value red-text";
    }
    
    document.getElementById("ce-wall").innerText = gex.positive_gamma_wall.toLocaleString('en-IN');
    document.getElementById("pe-wall").innerText = gex.negative_gamma_wall.toLocaleString('en-IN');
}

// Signal alerts panel
function updateSignalPanel(sig) {
    const container = document.getElementById("signal-container");
    const stateEl = document.getElementById("signal-state");
    
    // Reset classes
    container.className = "signal-section glass-card";
    
    if (sig.signal === "BUY CE") {
        container.classList.add("buy-ce");
        stateEl.innerText = "BUY CE";
    } else if (sig.signal === "BUY PE") {
        container.classList.add("buy-pe");
        stateEl.innerText = "BUY PE";
    } else {
        stateEl.innerText = "NO TRADE";
    }
    
    // Prob score
    document.getElementById("gauge-prob").innerText = `${sig.probability}%`;
    
    // Details
    document.getElementById("sig-entry").innerText = sig.entry > 0 ? sig.entry.toLocaleString('en-IN') : "--";
    document.getElementById("sig-sl").innerText = sig.sl > 0 ? sig.sl.toLocaleString('en-IN') : "--";
    document.getElementById("sig-t1").innerText = sig.target1 > 0 ? sig.target1.toLocaleString('en-IN') : "--";
    document.getElementById("sig-t2").innerText = sig.target2 > 0 ? sig.target2.toLocaleString('en-IN') : "--";
    document.getElementById("sig-rr").innerText = sig.risk_reward > 0 ? `1 : ${sig.risk_reward}` : "--";
    
    // AI commentary
    document.getElementById("sig-explanation").innerText = sig.ai_explanation;
}

// Option Chain Table renderer
function updateOptionChainTable(strikes, spot) {
    const tbody = document.getElementById("option-chain-body");
    tbody.innerHTML = "";
    
    strikes.forEach(row => {
        const tr = document.createElement("tr");
        
        // Determine in-the-money states
        // Call is ITM if strike < spot
        // Put is ITM if strike > spot
        const isCallITM = row.strike < spot;
        const isPutITM = row.strike > spot;
        
        if (isCallITM) tr.classList.add("itm-call");
        if (isPutITM) tr.classList.add("itm-put");
        
        // Formulate columns
        const ce_oi_chg = row.ce.chg_oi >= 0 ? `+${row.ce.chg_oi}` : row.ce.chg_oi;
        const pe_oi_chg = row.pe.chg_oi >= 0 ? `+${row.pe.chg_oi}` : row.pe.chg_oi;
        
        tr.innerHTML = `
            <td>${row.ce.oi.toLocaleString()} <span class="${row.ce.chg_oi >= 0 ? 'green-text' : 'red-text'}">(${ce_oi_chg})</span></td>
            <td>${row.ce.volume.toLocaleString()}</td>
            <td>${row.ce.iv.toFixed(1)}%</td>
            <td class="${row.ce.delta >= 0.5 ? 'green-text' : ''}">${row.ce.delta.toFixed(3)}</td>
            <td>${row.ce.gamma.toFixed(6)}</td>
            <td class="green-text">${row.ce.gex > 0 ? formatGEXValue(row.ce.gex) : '0.00'}</td>
            <td class="bold-text">${row.ce.ltp.toFixed(2)}</td>
            
            <td class="strike-col">${row.strike.toLocaleString()}</td>
            
            <td class="bold-text">${row.pe.ltp.toFixed(2)}</td>
            <td class="red-text">${row.pe.gex < 0 ? formatGEXValue(row.pe.gex) : '0.00'}</td>
            <td>${row.pe.gamma.toFixed(6)}</td>
            <td class="${row.pe.delta <= -0.5 ? 'red-text' : ''}">${row.pe.delta.toFixed(3)}</td>
            <td>${row.pe.iv.toFixed(1)}%</td>
            <td>${row.pe.volume.toLocaleString()}</td>
            <td>${row.pe.oi.toLocaleString()} <span class="${row.pe.chg_oi >= 0 ? 'green-text' : 'red-text'}">(${pe_oi_chg})</span></td>
        `;
        
        tbody.appendChild(tr);
    });
}

// Shared Plotly Layout Config
const darkPlotlyLayout = {
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: {
        color: '#b2ccd6',
        family: 'Outfit, sans-serif',
        size: 10
    },
    margin: { t: 30, b: 40, l: 60, r: 20 },
    xaxis: {
        gridcolor: 'rgba(255,255,255,0.05)',
        linecolor: 'rgba(255,255,255,0.1)',
        zeroline: false
    },
    yaxis: {
        gridcolor: 'rgba(255,255,255,0.05)',
        linecolor: 'rgba(255,255,255,0.1)',
        zeroline: true,
        zerolinecolor: 'rgba(255,255,255,0.15)'
    },
    showlegend: true,
    legend: {
        x: 0,
        y: 1.15,
        orientation: 'h',
        font: { size: 9 }
    }
};

// Draw GEX Curve
function drawGEXCurve(curve) {
    if (!curve.spot_prices || curve.spot_prices.length === 0) return;
    
    // Scale GEX to Crores
    const netGexCr = curve.net_gex.map(v => v / 10000000);
    
    const traceCurve = {
        x: curve.spot_prices,
        y: netGexCr,
        type: 'scatter',
        mode: 'lines',
        name: 'Net GEX',
        line: { color: '#ab47bc', width: 2.5 },
        fill: 'tozeroy',
        fillcolor: 'rgba(171, 71, 188, 0.05)'
    };
    
    const layout = JSON.parse(JSON.stringify(darkPlotlyLayout));
    layout.xaxis.title = 'Index Spot Price';
    layout.yaxis.title = 'Net GEX (INR Crores)';
    
    // Highlight Levels as Vertical Lines
    layout.shapes = [
        // Spot Price
        {
            type: 'line',
            x0: curve.current_spot,
            x1: curve.current_spot,
            y0: Math.min(...netGexCr),
            y1: Math.max(...netGexCr),
            line: { color: '#00e5ff', width: 1.5, dash: 'dash' },
            name: 'Spot'
        },
        // Flip Level
        {
            type: 'line',
            x0: curve.gamma_flip_level,
            x1: curve.gamma_flip_level,
            y0: Math.min(...netGexCr),
            y1: Math.max(...netGexCr),
            line: { color: '#ffb300', width: 1.5, dash: 'dash' },
            name: 'Flip'
        }
    ];
    
    // Render
    Plotly.newPlot('chart-gex-curve-plotly', [traceCurve], layout, { displayModeBar: false, responsive: true });
}

// Draw Call vs Put OI Profile
function drawOIProfile(oi) {
    if (!oi.strikes || oi.strikes.length === 0) return;
    
    const traceCall = {
        x: oi.strikes,
        y: oi.call_oi,
        type: 'bar',
        name: 'Call OI (CE)',
        marker: { color: '#4caf50' }
    };
    
    // Invert Put OI to show below axis (standard institutional profile view)
    const negPutOi = oi.put_oi.map(v => -v);
    const tracePut = {
        x: oi.strikes,
        y: negPutOi,
        type: 'bar',
        name: 'Put OI (PE)',
        marker: { color: '#f44336' }
    };
    
    const layout = JSON.parse(JSON.stringify(darkPlotlyLayout));
    layout.xaxis.title = 'Strike Prices';
    layout.yaxis.title = 'Open Interest (Contracts)';
    layout.barmode = 'relative';
    
    // Vertical line at current spot
    layout.shapes = [
        {
            type: 'line',
            x0: oi.current_spot,
            x1: oi.current_spot,
            y0: Math.min(...negPutOi) * 1.1,
            y1: Math.max(...oi.call_oi) * 1.1,
            line: { color: '#00e5ff', width: 1.5, dash: 'dash' }
        }
    ];
    
    Plotly.newPlot('chart-oi-plotly', [traceCall, tracePut], layout, { displayModeBar: false, responsive: true });
}

// Draw Level Timeline
function drawTimeline(timeline) {
    if (!timeline.timestamps || timeline.timestamps.length === 0) {
        // Draw empty indicator placeholder
        document.getElementById('chart-timeline-plotly').innerHTML = "<div class='no-trades' style='padding-top:120px;'>Collecting historical level changes...</div>";
        return;
    }
    
    const traceSpot = {
        x: timeline.timestamps,
        y: timeline.spot_prices,
        type: 'scatter',
        mode: 'lines+markers',
        name: 'Spot Price',
        line: { color: '#00e5ff', width: 2 }
    };
    
    const traceFlip = {
        x: timeline.timestamps,
        y: timeline.gamma_flip_levels,
        type: 'scatter',
        mode: 'lines',
        name: 'Gamma Flip',
        line: { color: '#ffb300', width: 1.5, dash: 'dash' }
    };
    
    const traceCEWall = {
        x: timeline.timestamps,
        y: timeline.positive_gamma_walls,
        type: 'scatter',
        mode: 'lines',
        name: 'CE Wall (Res)',
        line: { color: '#4caf50', width: 1, dash: 'dot' }
    };
    
    const tracePEWall = {
        x: timeline.timestamps,
        y: timeline.negative_gamma_walls,
        type: 'scatter',
        mode: 'lines',
        name: 'PE Wall (Supp)',
        line: { color: '#f44336', width: 1, dash: 'dot' }
    };
    
    const layout = JSON.parse(JSON.stringify(darkPlotlyLayout));
    layout.xaxis.title = 'Simulation Update Ticks';
    layout.yaxis.title = 'Price Index Levels';
    
    Plotly.newPlot('chart-timeline-plotly', [traceSpot, traceFlip, traceCEWall, tracePEWall], layout, { displayModeBar: false, responsive: true });
}

// Trigger Backtester Panel
async function toggleSnapshot() {
    const container = document.getElementById('snapshot-container');
    const isVisible = container.style.display !== 'none';
    container.style.display = isVisible ? 'none' : 'block';
    const btn = document.getElementById('toggle-snapshot-btn');
    btn.innerText = isVisible ? 'Show Full‑Day Snapshot' : 'Hide Full‑Day Snapshot';
    if (!isVisible) {
        // Load snapshot data when showing
        loadSnapshotData();
    }
}

// Fetch snapshot (full‑day) data and populate the snapshot metrics
async function loadSnapshotData() {
    try {
        const response = await fetch(`/api/data_compare?symbol=${activeSymbol}`);
        const data = await response.json();
        if (data.status === 'error') {
            console.error('Snapshot API error:', data.message);
            return;
        }
        const live = data.live;
        const snap = data.full_day;
        // Populate snapshot fields (using snapshot data)
        document.getElementById('spot-price-snap').innerText = snap.gex_summary.spot_price.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        document.getElementById('flip-level-snap').innerText = snap.gex_summary.gamma_flip_level.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        document.getElementById('net-gex-snap').innerText = formatGEXValue(snap.gex_summary.net_gex);
        document.getElementById('ce-wall-snap').innerText = snap.gex_summary.positive_gamma_wall.toLocaleString('en-IN');
        document.getElementById('pe-wall-snap').innerText = snap.gex_summary.negative_gamma_wall.toLocaleString('en-IN');
    } catch (err) {
        console.error('Failed to load snapshot data:', err);
    }
}

async function triggerBacktest() {
    const capital = parseFloat(document.getElementById("backtest-capital").value);
    const days = parseInt(document.getElementById("backtest-days").value);
    const btn = document.getElementById("run-backtest-btn");
    
    btn.disabled = true;
    btn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i> Testing...`;
    
    try {
        const response = await fetch("/api/backtest", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                symbol: activeSymbol,
                capital: capital,
                days: days
            })
        });
        
        const res = await response.json();
        
        if (res.status === "error") {
            alert(res.message);
            return;
        }
        
        // Update performance metrics
        document.getElementById("bt-winrate").innerText = `${res.win_rate}%`;
        document.getElementById("bt-cagr").innerText = `${res.cagr >= 0 ? '+' : ''}${res.cagr}%`;
        
        const ddEl = document.getElementById("bt-drawdown");
        ddEl.innerText = `${res.max_drawdown}%`;
        
        document.getElementById("bt-factor").innerText = res.profit_factor;
        document.getElementById("bt-sharpe").innerText = res.sharpe_ratio;
        
        // Render trades table
        const tbody = document.getElementById("trade-log-body");
        tbody.innerHTML = "";
        
        if (res.trade_log.length === 0) {
            tbody.innerHTML = `<tr><td colspan="9" class="no-trades">No trades generated during this backtest period.</td></tr>`;
        } else {
            res.trade_log.forEach(trade => {
                const tr = document.createElement("tr");
                const isProfit = trade.pnl_cash >= 0;
                
                tr.innerHTML = `
                    <td>${trade.trade_id}</td>
                    <td class="${trade.type === 'CE' ? 'green-text' : 'red-text'} bold-text">${trade.type}</td>
                    <td>${trade.entry_time}</td>
                    <td>${trade.exit_time}</td>
                    <td>${trade.entry_price.toLocaleString('en-IN')}</td>
                    <td>${trade.exit_price.toLocaleString('en-IN')}</td>
                    <td class="${isProfit ? 'green-text' : 'red-text'}">${isProfit ? '+' : ''}${trade.pnl_points}</td>
                    <td class="${isProfit ? 'green-text' : 'red-text'} bold-text">${isProfit ? '+' : ''}${trade.pnl_cash.toLocaleString('en-IN', {style: 'currency', currency: 'INR', maximumFractionDigits: 0})}</td>
                    <td><span class="status-badge ${trade.outcome.includes('Hit') && isProfit ? 'green-text' : 'red-text'}">${trade.outcome}</span></td>
                `;
                tbody.appendChild(tr);
            });
        }
        
    } catch (err) {
        console.error("Backtest request failed:", err);
        alert("Backtesting execution failed. Check server logs.");
    } finally {
        btn.disabled = false;
        btn.innerHTML = `<i class="fa-solid fa-play"></i> Run Backtest`;
    }
}
