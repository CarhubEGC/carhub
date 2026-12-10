// The whole file is inert outside /explore: the asset registry serves it on
// every page, so each entry point checks for the search form first.
function on_explore_page() {
    return document.getElementById('filters') !== null;
}

function escapeExploreHtml(value) {
    const entities = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
    return String(value ?? '').replace(/[&<>"']/g, character => entities[character]);
}

document.addEventListener('DOMContentLoaded', () => {
    if (!on_explore_page()) return;
    send_query();
});

function send_query() {
    document.getElementById('results_not_found').style.display = 'none';
    const filters = document.querySelectorAll('#filters input, #filters select');

    // Sequencing guard: each new query supersedes the previous one, so the
    // in-flight request is aborted before a new one starts. Only the latest
    // response can repaint the result list.
    let inFlightController = null;

    filters.forEach(filter => {
        ['input', 'change'].forEach(eventType => filter.addEventListener(eventType, () => {
            const csrfToken = document.getElementById('csrf_token').value;
            const tags = document.getElementById('tags').value
                .split(',')
                .map(tag => tag.trim())
                .filter(Boolean);

            const searchCriteria = {
                csrf_token: csrfToken,
                query: document.querySelector('#query').value,
                publication_type: document.querySelector('#publication_type').value,
                dataset_type: document.querySelector('#dataset_type').value,
                sorting: document.querySelector('[name="sorting"]:checked').value,
                tags,
                author: document.getElementById('author').value.trim(),
                date_from: document.getElementById('date_from').value,
                date_to: document.getElementById('date_to').value,
                min_models: document.getElementById('min_models').value,
                max_models: document.getElementById('max_models').value,
            };

            const urlParams = new URLSearchParams();
            Object.entries(searchCriteria).forEach(([key, value]) => {
                if (key === 'csrf_token' || key === 'tags' || value === '' ||
                    (['publication_type', 'dataset_type'].includes(key) && value === 'any') ||
                    (key === 'sorting' && value === 'newest')) return;
                urlParams.set(key, value);
            });
            tags.forEach(tag => urlParams.append('tags', tag));
            const serializedFilters = urlParams.toString();
            window.history.replaceState(
                null,
                '',
                `${window.location.pathname}${serializedFilters ? `?${serializedFilters}` : ''}${window.location.hash}`
            );

            if (inFlightController !== null) {
                inFlightController.abort();
            }
            inFlightController = new AbortController();

            fetch('/explore', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify(searchCriteria),
                signal: inFlightController.signal,
            })
                .then(response => {
                    if (!response.ok) throw new Error(`Search failed (${response.status})`);
                    return response.json();
                })
                .then(data => {

                    document.getElementById('results').innerHTML = '';

                    // results counter
                    const resultCount = data.length;
                    const resultText = resultCount === 1 ? 'dataset' : 'datasets';
                    document.getElementById('results_number').textContent = `${resultCount} ${resultText} found`;

                    if (resultCount === 0) {
                        document.getElementById("results_not_found").style.display = "block";
                    } else {
                        document.getElementById("results_not_found").style.display = "none";
                    }


                    data.forEach(dataset => {
                        let card = document.createElement('div');
                        card.className = 'col-12';
                        card.innerHTML = `
                            <div class="card">
                                <div class="card-body">
                                    <div class="d-flex align-items-center justify-content-between">
                                        <h3><a href="${escapeExploreHtml(dataset.url)}">${escapeExploreHtml(dataset.title)}</a></h3>
                                        <div>
                                            <span class="badge bg-secondary">${escapeExploreHtml(dataset.type_label)}</span>
                                            <span class="badge bg-primary" style="cursor: pointer;" data-publication-filter>${escapeExploreHtml(dataset.publication_type)}</span>
                                        </div>
                                    </div>
                                    <p class="text-secondary">${formatDate(dataset.created_at)}</p>
                                    <p class="text-secondary">
                                        ${dataset.downloads} downloads · ${dataset.views} unique views
                                    </p>

                                    <div class="row mb-2">

                                        <div class="col-md-4 col-12">
                                            <span class=" text-secondary">
                                                Description
                                            </span>
                                        </div>
                                        <div class="col-md-8 col-12">
                                            <p class="card-text">${escapeExploreHtml(dataset.description)}</p>
                                        </div>

                                    </div>

                                    <div class="row mb-2">

                                        <div class="col-md-4 col-12">
                                            <span class=" text-secondary">
                                                Authors
                                            </span>
                                        </div>
                                        <div class="col-md-8 col-12">
                                            ${dataset.authors.map(author => `
                                                <p class="p-0 m-0">${escapeExploreHtml(author.name)}${author.affiliation ? ` (${escapeExploreHtml(author.affiliation)})` : ''}${author.orcid ? ` (${escapeExploreHtml(author.orcid)})` : ''}</p>
                                            `).join('')}
                                        </div>

                                    </div>

                                    <div class="row mb-2">

                                        <div class="col-md-4 col-12">
                                            <span class=" text-secondary">
                                                Tags
                                            </span>
                                        </div>
                                        <div class="col-md-8 col-12">
                                            ${dataset.tags.map(tag => `<span class="badge bg-primary me-1" style="cursor: pointer;" data-tag-filter>${escapeExploreHtml(tag)}</span>`).join('')}
                                        </div>

                                    </div>

                                    <div class="row">

                                        <div class="col-md-4 col-12">

                                        </div>
                                        <div class="col-md-8 col-12">
                                            <a href="${escapeExploreHtml(dataset.url)}" class="btn btn-outline-primary btn-sm" id="search" style="border-radius: 5px;">
                                                View dataset
                                            </a>
                                            <a href="/dataset/download/${dataset.id}" class="btn btn-outline-primary btn-sm" id="search" style="border-radius: 5px;">
                                                Download (${dataset.total_size_in_human_format})
                                            </a>
                                        </div>


                                    </div>

                                </div>
                            </div>
                        `;

                        card.querySelector('[data-publication-filter]').addEventListener('click', event => {
                            set_publication_type_as_query(event.currentTarget.textContent);
                        });
                        card.querySelectorAll('[data-tag-filter]').forEach(tag => {
                            tag.addEventListener('click', event => set_tag_as_query(event.currentTarget.textContent));
                        });
                        document.getElementById('results').appendChild(card);
                    });
                })
                .catch(error => {
                    // Aborted requests are superseded queries, not failures.
                    if (error.name === 'AbortError') return;
                    console.error(error);
                });
        }));
    });
}

function formatDate(dateString) {
    const options = {day: 'numeric', month: 'long', year: 'numeric', hour: 'numeric', minute: 'numeric'};
    const date = new Date(dateString);
    return date.toLocaleString('en-US', options);
}

function set_tag_as_query(tagName) {
    const tagsInput = document.getElementById('tags');
    const tags = tagsInput.value.split(',').map(tag => tag.trim()).filter(Boolean);
    if (!tags.includes(tagName.trim())) tags.push(tagName.trim());
    tagsInput.value = tags.join(', ');
    tagsInput.dispatchEvent(new Event('input', {bubbles: true}));
}

function set_publication_type_as_query(publicationType) {
    const publicationTypeSelect = document.getElementById('publication_type');
    for (let i = 0; i < publicationTypeSelect.options.length; i++) {
        if (publicationTypeSelect.options[i].text === publicationType.trim()) {
            // Set the value of the select to the value of the matching option
            publicationTypeSelect.value = publicationTypeSelect.options[i].value;
            break;
        }
    }
    publicationTypeSelect.dispatchEvent(new Event('input', {bubbles: true}));
}

// Guarded: the asset registry serves every feature's script on every page, so
// this file also loads where the explore form does not exist.
if (document.getElementById('clear-filters')) {
    document.getElementById('clear-filters').addEventListener('click', clearFilters);
}

function clearFilters() {
    document.querySelectorAll('#filters input:not([type="hidden"])').forEach(input => {
        if (input.type === 'radio') {
            input.checked = input.value === 'newest';
        } else {
            input.value = '';
        }
    });
    document.getElementById('publication_type').value = 'any';
    document.getElementById('dataset_type').value = 'any';
    document.getElementById('query').dispatchEvent(new Event('input', {bubbles: true}));
}

document.addEventListener('DOMContentLoaded', () => {
    if (!on_explore_page()) return;
    document.getElementById('query').dispatchEvent(new Event('input', {bubbles: true}));
});
