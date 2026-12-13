/// CrunchCo Supply Chain Tools - REST dispatch (%CSP.REST).
/// Thin ObjectScript shell: every route delegates to Embedded Python
/// (crunchco_iris.py -> crunchco.py) reading the loaded SCO dataset
/// from SC_Data.* tables in namespace SC.
Class CrunchCo.REST Extends %CSP.REST
{

Parameter HandleCorsRequest = 1;

XData UrlMap [ XMLNamespace = "http://www.intersystems.com/urlmap" ]
{
<Routes>
<Route Url="/" Method="GET" Call="Dashboard"/>
<Route Url="/health" Method="GET" Call="Health"/>
<Route Url="/fefo/summary" Method="GET" Call="FefoSummary"/>
<Route Url="/fefo/lots" Method="GET" Call="FefoLots"/>
<Route Url="/kpi/suppliers" Method="GET" Call="SupplierKpi"/>
<Route Url="/humidity/alerts" Method="GET" Call="HumidityAlerts"/>
</Routes>
}

ClassMethod Dashboard() As %Status
{
	set %response.ContentType = "text/html; charset=utf-8"
	write ..DashboardHTML()
	quit $$$OK
}

ClassMethod DashboardHTML() As %String [ Language = python ]
{
import pathlib
for candidate in ("/usr/irissys/mgr/python/dashboard.html",
                  "/opt/crunchco/dashboard.html"):
    path = pathlib.Path(candidate)
    if path.exists():
        return path.read_text(encoding="utf-8")
return "<h1>CrunchCo dashboard file not installed</h1>"
}

ClassMethod Health() As %Status
{
	set %response.ContentType = "application/json"
	write ..HealthJSON()
	quit $$$OK
}

ClassMethod HealthJSON() As %String [ Language = python ]
{
import crunchco_iris
return crunchco_iris.health_json()
}

ClassMethod FefoSummary() As %Status
{
	set %response.ContentType = "application/json"
	write ..FefoSummaryJSON()
	quit $$$OK
}

ClassMethod FefoSummaryJSON() As %String [ Language = python ]
{
import crunchco_iris
return crunchco_iris.fefo_summary_json()
}

ClassMethod FefoLots() As %Status
{
	set %response.ContentType = "application/json"
	write ..FefoLotsJSON(%request.Get("within_days", 30), %request.Get("limit", 8))
	quit $$$OK
}

ClassMethod FefoLotsJSON(withinDays As %Integer, limit As %Integer) As %String [ Language = python ]
{
import crunchco_iris
return crunchco_iris.fefo_lots_json(withinDays, limit)
}

ClassMethod SupplierKpi() As %Status
{
	set %response.ContentType = "application/json"
	write ..SupplierKpiJSON()
	quit $$$OK
}

ClassMethod SupplierKpiJSON() As %String [ Language = python ]
{
import crunchco_iris
return crunchco_iris.supplier_kpi_json()
}

ClassMethod HumidityAlerts() As %Status
{
	set %response.ContentType = "application/json"
	write ..HumidityAlertsJSON(%request.Get("rh", ""))
	quit $$$OK
}

ClassMethod HumidityAlertsJSON(rh As %String) As %String [ Language = python ]
{
import crunchco_iris
return crunchco_iris.humidity_alerts_json(rh if rh != "" else None)
}

/// Create (or update) the /crunchco web application. Called by the IPM
/// module.xml <Invoke> on package install; wire-iris.sh does the same
/// for the Docker install path.
ClassMethod InstallWebApp() As %Status
{
	new $namespace
	set $namespace = "%SYS"
	kill props
	set props("NameSpace") = "SC"
	set props("DispatchClass") = "CrunchCo.REST"
	set props("AutheEnabled") = 64
	set props("Enabled") = 1
	set props("MatchRoles") = ":%All"
	set props("Description") = "CrunchCo Supply Chain Tools (Embedded Python + %CSP.REST)"
	set props("Name") = "/crunchco"
	if ##class(Security.Applications).Exists("/crunchco") {
		set sc = ##class(Security.Applications).Modify("/crunchco", .props)
	} else {
		set sc = ##class(Security.Applications).Create("/crunchco", .props)
	}
	quit sc
}

}
