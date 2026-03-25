"""
JavaScript Selector Capture
---------------------------
Injects JS into the browser to capture real CSS selectors
of elements that the LLM agent interacts with.
"""

# JavaScript to inject into the page
CAPTURE_SELECTOR_JS = """
(function() {
    // Get the currently focused element
    const activeEl = document.activeElement;
    
    if (!activeEl || activeEl === document.body || activeEl === document.documentElement) {
        return null;
    }
    
    // Build selector strategies
    const result = {
        tag: activeEl.tagName.toLowerCase(),
        id: activeEl.id || null,
        name: activeEl.getAttribute('name') || null,
        type: activeEl.getAttribute('type') || null,
        placeholder: activeEl.getAttribute('placeholder') || null,
        ariaLabel: activeEl.getAttribute('aria-label') || null,
        className: activeEl.className || null,
        value: activeEl.value || null,
        selector: null,
        xpath: null,
        label: null
    };
    
    // Strategy 1: ID selector (best)
    if (result.id) {
        result.selector = '#' + result.id;
        return result;
    }
    
    // Strategy 2: Name attribute
    if (result.name) {
        result.selector = result.tag + '[name="' + result.name + '"]';
        return result;
    }
    
    // Strategy 3: Unique placeholder
    if (result.placeholder) {
        result.selector = result.tag + '[placeholder="' + result.placeholder + '"]';
        return result;
    }
    
    // Strategy 4: aria-label
    if (result.ariaLabel) {
        result.selector = result.tag + '[aria-label="' + result.ariaLabel + '"]';
        return result;
    }
    
    // Strategy 5: Build CSS path
    function getCssPath(el) {
        if (!el || el === document.body) return '';
        
        let path = [];
        while (el && el !== document.body) {
            let selector = el.tagName.toLowerCase();
            
            if (el.id) {
                selector = '#' + el.id;
                path.unshift(selector);
                break;
            } else {
                let sibling = el;
                let nth = 1;
                while (sibling.previousElementSibling) {
                    sibling = sibling.previousElementSibling;
                    if (sibling.tagName === el.tagName) nth++;
                }
                if (nth > 1 || el.nextElementSibling) {
                    selector += ':nth-of-type(' + nth + ')';
                }
            }
            path.unshift(selector);
            el = el.parentElement;
        }
        return path.join(' > ');
    }
    
    result.selector = getCssPath(activeEl);
    
    // Try to find associated label
    if (result.id) {
        const label = document.querySelector('label[for="' + result.id + '"]');
        if (label) result.label = label.textContent.trim();
    }
    
    // Look for nearby label
    if (!result.label) {
        const parent = activeEl.closest('div, fieldset, label');
        if (parent) {
            const labelEl = parent.querySelector('label, .label, [class*="label"]');
            if (labelEl) result.label = labelEl.textContent.trim();
        }
    }
    
    return result;
})();
"""

CAPTURE_LAST_CLICKED_JS = """
(function() {
    // For click actions, we track via a global variable set by mutation observer
    // If not available, try to get from recently focused
    
    if (window.__lastClickedElement) {
        const el = window.__lastClickedElement;
        const result = {
            tag: el.tagName.toLowerCase(),
            id: el.id || null,
            name: el.getAttribute('name') || null,
            selector: null,
            role: el.getAttribute('role') || null,
            text: el.textContent ? el.textContent.trim().substring(0, 50) : null
        };
        
        if (result.id) {
            result.selector = '#' + result.id;
        } else if (result.role) {
            result.selector = '[role="' + result.role + '"]';
        }
        
        return result;
    }
    
    return null;
})();
"""

INSTALL_CLICK_TRACKER_JS = """
(function() {
    if (window.__clickTrackerInstalled) return;
    
    document.addEventListener('click', function(e) {
        window.__lastClickedElement = e.target;
    }, true);
    
    window.__clickTrackerInstalled = true;
})();
"""


async def capture_focused_element_selector(page) -> dict:
    """
    Capture the CSS selector of the currently focused element.
    Call this RIGHT AFTER an input action.
    """
    try:
        result = await page.evaluate(CAPTURE_SELECTOR_JS)
        return result
    except Exception as e:
        print(f"[JSCapture] Error capturing selector: {e}")
        return None


async def install_click_tracker(page):
    """
    Install a click tracker on the page.
    Call this when navigating to a new page.
    """
    try:
        await page.evaluate(INSTALL_CLICK_TRACKER_JS)
    except Exception as e:
        print(f"[JSCapture] Error installing click tracker: {e}")


async def capture_last_clicked_selector(page) -> dict:
    """
    Capture the selector of the last clicked element.
    Call this RIGHT AFTER a click action.
    """
    try:
        result = await page.evaluate(CAPTURE_LAST_CLICKED_JS)
        return result
    except Exception as e:
        print(f"[JSCapture] Error capturing clicked element: {e}")
        return None


def build_best_selector(capture_result: dict) -> tuple:
    """
    From the capture result, build the best selector.
    Returns: (selector_value, selector_type)
    """
    if not capture_result:
        return None, None
    
    # Priority order for selectors
    if capture_result.get('id'):
        return f"#{capture_result['id']}", "id"
    
    if capture_result.get('name'):
        tag = capture_result.get('tag', 'input')
        return f'{tag}[name="{capture_result["name"]}"]', "name"
    
    if capture_result.get('placeholder'):
        tag = capture_result.get('tag', 'input')
        return f'{tag}[placeholder="{capture_result["placeholder"]}"]', "css"
    
    if capture_result.get('ariaLabel'):
        tag = capture_result.get('tag', '*')
        return f'{tag}[aria-label="{capture_result["ariaLabel"]}"]', "css"
    
    if capture_result.get('selector'):
        return capture_result['selector'], "css"
    
    return None, None


def infer_field_name_from_capture(capture_result: dict, typed_value: str = None) -> str:
    """
    Infer a semantic field name from the capture result.
    """
    if not capture_result:
        return "unknown"
    
    # Try label first
    if capture_result.get('label'):
        label = capture_result['label'].lower()
        label = label.replace(' ', '_').replace('-', '_')
        # Remove special chars
        label = ''.join(c for c in label if c.isalnum() or c == '_')
        return label[:50]  # Limit length
    
    # Try placeholder
    if capture_result.get('placeholder'):
        ph = capture_result['placeholder'].lower()
        ph = ph.replace(' ', '_').replace('-', '_')
        ph = ''.join(c for c in ph if c.isalnum() or c == '_')
        return ph[:50]
    
    # Try name attribute
    if capture_result.get('name'):
        return capture_result['name'][:50]
    
    # Try ID
    if capture_result.get('id'):
        return capture_result['id'][:50]
    
    # Try aria-label
    if capture_result.get('ariaLabel'):
        al = capture_result['ariaLabel'].lower()
        al = al.replace(' ', '_')
        return al[:50]
    
    return "unknown_field"